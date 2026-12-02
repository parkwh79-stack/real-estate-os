"""Server-built PDF candidate for the immutable report publication workflow."""

import base64
from collections.abc import Mapping
from hashlib import sha256
import json
import re
from typing import Any

import fitz

from agents.report_export_agent import ReportExportAgent
from agents.visual_qa_agent import VisualQAAgent


PDF_LAYOUT_SCHEMA_VERSION = "realytics-report-pdf-layout-v1"
PDF_LAYOUT_RENDERER_VERSION = "realytics-pf-pdf-1"
_SUPPORTED_PDF_PRODUCERS = {
    "realytics-pf-pdf-1": (
        ReportExportAgent._PDF_HEADER_V1 + ReportExportAgent._PDF_PUBLICATION_MARKER_V1,
        ReportExportAgent._normalize_publication_pdf_v1,
    ),
}
_RASTER_DPI = 96
_MAX_PDF_PAGES = 250
_MAX_PDF_BYTES = 12 * 1024 * 1024
_MAX_ENCODED_BYTES = 4 * ((_MAX_PDF_BYTES + 2) // 3)
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_REPORT_ID = re.compile(r"[A-Za-z0-9._-]{1,40}")
_LAYOUT_KEYS = frozenset({
    "schemaVersion", "rendererVersion", "baselineId", "pageCount",
    "pageHashes", "normalizedSha256", "pdfSha256",
})


def _is_digest(value: Any) -> bool:
    return isinstance(value, str) and _HEX_DIGEST.fullmatch(value) is not None


def _baseline_id(layout: Mapping[str, Any]) -> str:
    # The downloadable file retains its identity. Its exact digest binds the
    # export below, while the comparison key only uses normalized render facts.
    identity_fields = {
        key: layout[key] for key in (
            "schemaVersion", "rendererVersion", "normalizedSha256",
            "pageCount", "pageHashes",
        )
    }
    payload = json.dumps(identity_fields, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode("ascii")).hexdigest()


def _verified_record_seal(record: Mapping[str, Any]) -> str:
    # The report repository also uses the candidate verifier inside the
    # publication transaction. Import here to share the canonical seal.
    from db.repositories.report_repository import _verified_report_content_sha256

    version = record.get("version")
    report_id = record.get("report_id")
    if (
        not isinstance(report_id, str) or not _REPORT_ID.fullmatch(report_id)
        or type(version) is not int or not 1 <= version <= 2_147_483_647
        or not isinstance(record.get("project_id"), str) or not record["project_id"].strip()
        or not isinstance(record.get("run_id"), str) or not record["run_id"].strip()
        or not isinstance(record.get("report"), dict) or not record["report"]
        or not isinstance(record.get("report_markdown"), str) or not record["report_markdown"].strip()
    ):
        raise ValueError("저장된 PF 보고서의 번호·버전 또는 실행 기록을 확인할 수 없습니다.")
    metadata = record.get("metadata")
    stored = metadata.get("content_sha256") if isinstance(metadata, Mapping) else None
    if not isinstance(stored, str) or not stored.startswith("sha256:") or not _is_digest(stored[7:]):
        raise ValueError("저장된 PF 보고서의 본문 검증값이 없습니다.")
    return _verified_report_content_sha256(record)


def render_report_pdf_candidate(record: dict) -> dict:
    """Render and check the same PDF bytes eventually offered for publication."""
    _verified_record_seal(record)
    if record.get("status") != "draft":
        raise ValueError("발행 검토용 PDF는 저장된 초안에서 만들 수 있습니다.")
    renderer = ReportExportAgent()
    pdf = renderer._render_pdf(record, publication=True, page_limit=_MAX_PDF_PAGES)
    if len(pdf) > _MAX_PDF_BYTES:
        raise ValueError("발행 검토용 PDF의 파일 크기 한도를 넘었습니다.")
    try:
        structure = VisualQAAgent().analyze_pdf_structure(pdf)
    except (OSError, RuntimeError) as exc:
        raise ValueError("발행 검토용 PDF의 구조를 확인하지 못했습니다.") from exc
    if structure["status"] != "passed" or not 1 <= structure["total_pages"] <= _MAX_PDF_PAGES:
        raise ValueError("발행 검토용 PDF의 A4 여백·겹침·빈 페이지·결재 안내를 확인해 주세요.")

    _, normalize = _SUPPORTED_PDF_PRODUCERS[PDF_LAYOUT_RENDERER_VERSION]
    normalized_pdf = normalize(pdf, record["report_id"], record["version"])
    page_hashes = []
    try:
        with fitz.open(stream=normalized_pdf, filetype="pdf") as document:
            if len(document) != structure["total_pages"]:
                raise ValueError("보고서 번호와 버전 정규화가 PDF의 페이지 구성을 변경했습니다.")
            for page in document:
                rendered_page = page.get_pixmap(dpi=_RASTER_DPI, colorspace=fitz.csGRAY, alpha=False)
                digest = sha256(f"{rendered_page.width}x{rendered_page.height}:".encode("ascii"))
                digest.update(rendered_page.samples_mv)
                page_hashes.append(digest.hexdigest())
    except RuntimeError as exc:
        raise ValueError("발행 검토용 PDF의 비교 이미지를 생성하지 못했습니다.") from exc

    exported = renderer._binary_export(record, "pdf", "pdf", "application/pdf", pdf)
    layout = {
        "schemaVersion": PDF_LAYOUT_SCHEMA_VERSION,
        "rendererVersion": PDF_LAYOUT_RENDERER_VERSION,
        "pageCount": structure["total_pages"],
        "pageHashes": page_hashes,
        "normalizedSha256": sha256(normalized_pdf).hexdigest(),
        "pdfSha256": exported["sha256"],
    }
    layout["baselineId"] = _baseline_id(layout)
    return {**exported, "pdf_layout": layout}


def verify_report_pdf_candidate(record: Mapping[str, Any], export: Mapping[str, Any]) -> dict:
    """Validate saved export bytes and their canonical layout proof without rerendering."""
    report_seal = _verified_record_seal(record)
    layout = export.get("pdf_layout")
    if (
        not isinstance(layout, dict) or layout.keys() != _LAYOUT_KEYS
        or layout["schemaVersion"] != PDF_LAYOUT_SCHEMA_VERSION
        or not isinstance(layout["rendererVersion"], str)
        or layout["rendererVersion"] not in _SUPPORTED_PDF_PRODUCERS
        or not all(_is_digest(layout[key]) for key in ("baselineId", "normalizedSha256", "pdfSha256"))
        or type(layout["pageCount"]) is not int or not 1 <= layout["pageCount"] <= _MAX_PDF_PAGES
        or not isinstance(layout["pageHashes"], list) or len(layout["pageHashes"]) != layout["pageCount"]
        or not all(_is_digest(page_hash) for page_hash in layout["pageHashes"])
        or _baseline_id(layout) != layout["baselineId"]
    ):
        raise ValueError("저장된 PDF의 발행용 배치 검증 기록이 없거나 변경되었습니다.")
    encoded = export.get("content")
    if (
        not isinstance(export.get("export_id"), str) or not export["export_id"].strip()
        or export.get("report_id") != record["report_id"]
        or export.get("project_id") != record["project_id"]
        or type(export.get("version")) is not int or export["version"] != record["version"]
        or export.get("report_content_sha256") != report_seal
        or export.get("format") != "pdf" or export.get("content_type") != "application/pdf"
        or export.get("content_encoding") != "base64"
        or not isinstance(encoded, str) or not 0 < len(encoded) <= _MAX_ENCODED_BYTES
        or type(export.get("byte_size")) is not int
    ):
        raise ValueError("발행 검토용 PDF가 현재 저장 보고서와 일치하지 않습니다.")
    try:
        pdf = base64.b64decode(encoded, validate=True)
    except ValueError:
        raise ValueError("발행 검토용 PDF의 파일 형식이 변경되었습니다.") from None
    header, normalize = _SUPPORTED_PDF_PRODUCERS[layout["rendererVersion"]]
    if (
        not pdf.startswith(header)
        or len(pdf) != export["byte_size"] or len(pdf) > _MAX_PDF_BYTES
        or sha256(pdf).hexdigest() != export.get("sha256") or layout["pdfSha256"] != export["sha256"]
    ):
        raise ValueError("발행 검토용 PDF의 파일 내용이 변경되었습니다.")
    normalized_pdf = normalize(pdf, record["report_id"], record["version"])
    if sha256(normalized_pdf).hexdigest() != layout["normalizedSha256"]:
        raise ValueError("발행 검토용 PDF와 비교 기준의 본문이 일치하지 않습니다.")
    return dict(layout, pageHashes=list(layout["pageHashes"]))

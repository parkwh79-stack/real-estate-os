from __future__ import annotations

"""Deterministic Korean jibun-address mining from archived source documents.

LLM parsing sometimes misses the site address (image-heavy PDFs, no-space
cover text like "경기도용인시기흥구상갈동13번지일대"). This module extracts
addresses with a regex over the archived PDF text — deterministic, offline,
and with provenance (which file, which excerpt) so the auto-supplement log can
show exactly where the address came from. Nothing is guessed: no match → None.
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_SIDO = (
    "서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|"
    "세종특별자치시|경기도|강원특별자치도|강원도|충청북도|충청남도|전북특별자치도|"
    "전라북도|전라남도|경상북도|경상남도|제주특별자치도|제주도"
)

# Matches spaced AND no-space jibun addresses:
#   "경기도 용인시 기흥구 상갈동 13번지 일원"
#   "경기도용인시기흥구상갈동13번지일대"
#   "대구광역시 달서구 본동 743"
ADDRESS_RE = re.compile(
    rf"(?P<sido>{_SIDO})?\s*"
    r"(?P<si>[가-힣]{1,8}[시군]|서울(?=\s*[가-힣]{1,6}구))\s*"
    r"(?P<gu>[가-힣]{1,6}구)?\s*"
    r"(?P<dong>[가-힣]{1,10}(?:동(?:[1-9]가)?|읍|면|리|[1-9]가))\s*"
    r"(?P<jibun>산?\s*\d+(?:[ \t]*-[ \t]*\d+)?)\s*(?:번지)?"
)

_REPRESENTATIVE_DOCUMENT_TYPES = {"business_plan", "basic_architectural_plan", "investment_committee_memo"}
_DOCUMENT_TYPES_TO_SCAN = _REPRESENTATIVE_DOCUMENT_TYPES | {"land_evidence", "land_ledger"}
_MAX_REPRESENTATIVE_DOCUMENTS = 3
_MAX_PAGES = 8
_MAX_CHARS = 40_000


_SIDO_LIST = sorted(_SIDO.split("|"), key=len, reverse=True)
_LOT_HYPHENS = str.maketrans("‐‑‒–−", "-----")
_PROJECT_DONG_TITLE = re.compile(
    r"^\s*(?P<dong>[가-힣]{2,8}(?:동(?:[1-9]가)?|[1-9]가))"
    r"(?=\s*(?:$|(?:역세권|주상복합|복합개발|개발|신축|사업|PF)(?:\s|$)))",
    re.IGNORECASE,
)


def normalize_address_match(match: re.Match) -> str:
    sido = match.group("sido")
    si = match.group("si") or ""
    # Leftmost matching can start at preceding whitespace and skip the optional
    # sido group, leaving it fused into si ("경기도용인시") — split it back out.
    if not sido:
        for candidate in _SIDO_LIST:
            if si.startswith(candidate) and len(si) > len(candidate):
                sido, si = candidate, si[len(candidate):]
                break
    parts = [
        sido,
        si,
        match.group("gu"),
        match.group("dong"),
        re.sub(r"\s+", "", match.group("jibun") or ""),
    ]
    return " ".join(p for p in parts if p)


def mine_addresses_from_text(text: str) -> List[Dict[str, str]]:
    """All distinct jibun addresses found in text, in order of appearance."""
    found: List[Dict[str, str]] = []
    seen: set[str] = set()
    original = text or ""
    for match in ADDRESS_RE.finditer(original.translate(_LOT_HYPHENS)):
        normalized = normalize_address_match(match)
        # Require at least si+dong+jibun; skip degenerate fragments.
        if not (match.group("si") and match.group("dong") and match.group("jibun")):
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        found.append({"address": normalized, "excerpt": original[match.start():match.end()].strip()[:120]})
    return found


def _pdf_text(path: Path) -> str:
    import fitz  # PyMuPDF — lazy so non-PDF callers don't pay the import

    try:
        doc = fitz.open(str(path))
    except Exception:
        return ""
    try:
        return "\f".join(page.get_text() for page in doc[:_MAX_PAGES])[:_MAX_CHARS]
    finally:
        doc.close()


def _pdf_text_bytes(content: bytes) -> str:
    import fitz

    try:
        doc = fitz.open(stream=content, filetype="pdf")
    except Exception:
        return ""
    try:
        return "\f".join(page.get_text() for page in doc[:_MAX_PAGES])[:_MAX_CHARS]
    finally:
        doc.close()


def _default_archive_root() -> Path:
    from core.runtime_paths import runtime_data_dir

    return runtime_data_dir() / "uploads"


def _project_dong_title(project_data: Dict[str, Any]) -> str:
    project = project_data.get("project")
    name = project.get("name") if isinstance(project, dict) else None
    match = _PROJECT_DONG_TITLE.match(str(name or ""))
    return match["dong"] if match else ""


def _is_legacy_memo_pdf(name: str, doc: Dict[str, Any]) -> bool:
    if doc.get("documentType") != "feasibility_workbook":
        return False
    from agents.document_classifier_agent import classify_document

    return classify_document(name, detected_format="pdf")["documentType"] == "investment_committee_memo"


def _representative_documents(
    documents: List[Dict[str, Any]], title_dong: str, tenant_id: str | None,
) -> List[Dict[str, Any]]:
    selected = []
    for doc in documents:
        name = str(doc.get("originalFileName") or "")
        if Path(name).suffix.lower() != ".pdf" or (tenant_id and doc.get("archiveTenantId") != tenant_id):
            continue
        if doc.get("documentType") in _REPRESENTATIVE_DOCUMENT_TYPES or _is_legacy_memo_pdf(name, doc):
            selected.append(doc)
    if len(selected) <= _MAX_REPRESENTATIVE_DOCUMENTS:
        return selected
    # When more files compete for the bounded scan, choose only documents
    # whose own filenames mention the project's explicit neighborhood.
    title_stem = title_dong.removesuffix("동")
    if not title_stem:
        return []
    matching = [
        doc for doc in selected
        if title_stem in str(doc.get("originalFileName") or "")
    ]
    return matching if len(matching) <= _MAX_REPRESENTATIVE_DOCUMENTS else []


def mine_project_address(
    project_id: str,
    project_data: Dict[str, Any],
    *,
    archive_root: Optional[Path] = None,
    upload_archive_repository=None,
    representative_only: bool = False,
) -> Optional[Dict[str, Any]]:
    """Best jibun address mined from the project's archived documents.

    Returns {"address", "provenance": {"source", "documentFileName", "excerpt"}}
    or None when nothing matches. A representative-only preview accepts
    exactly one distinct address from bounded, classified original PDFs.
    """
    from db.repositories.request_project_repository import current_project_scope
    from storage import storage_backend

    normalized = storage_backend() in {"postgres", "postgresql"}
    scope = current_project_scope() if normalized else None
    if normalized and scope is None:
        return None
    root = None if normalized else (archive_root or _default_archive_root()) / str(project_id)
    archive_repository = upload_archive_repository
    if archive_repository is None and (normalized or archive_root is None):
        from db.repositories.upload_archive_repository import UploadArchiveRepository

        archive_repository = UploadArchiveRepository()

    documents = [doc for doc in (project_data.get("source_documents") or []) if isinstance(doc, dict)]
    title_dong = _project_dong_title(project_data) if representative_only else ""
    if representative_only:
        documents = _representative_documents(documents, title_dong, scope.tenant_id if normalized else None)
        if not documents:
            return None
    # Scan classified documents first (provenance-rich), then any leftover PDFs.
    scanned: set[str] = set()
    ordered: List[Dict[str, Any]] = [
        doc
        for doc in documents
        if str(doc.get("documentType") or "") in _DOCUMENT_TYPES_TO_SCAN
    ] + [doc for doc in documents if str(doc.get("documentType") or "") not in _DOCUMENT_TYPES_TO_SCAN]

    candidates: List[Dict[str, Any]] = []
    for doc in ordered:
        if normalized and doc.get("archiveTenantId") != scope.tenant_id:
            continue
        archive_id = str(doc.get("archiveId") or doc.get("originalFileHash") or "")
        if not archive_id:
            continue
        filename = str(doc.get("originalFileName") or "")
        suffix = Path(filename).suffix.lower() or ".pdf"
        if suffix != ".pdf":
            continue
        text = ""
        source_identity = ""
        if archive_repository is not None:
            resolved = archive_repository.resolve_download_metadata(project_id, doc)
            if resolved and (not normalized or (
                resolved.get("archiveTenantId") == scope.tenant_id
                and resolved.get("archiveBackend") in {"s3", "gcs"}
                and resolved.get("archiveIntegrityStatus") == "verified"
            )):
                resolved_path = resolved.get("path")
                if resolved_path and not normalized:
                    source_identity = str(resolved_path)
                    text = _pdf_text(Path(resolved_path))
                elif resolved.get("content") is not None:
                    source_identity = str(resolved.get("archiveObjectKey") or archive_id)
                    text = _pdf_text_bytes(resolved["content"])
        if not text and root is not None:
            path = root / f"{archive_id}{suffix}"
            if path.exists():
                source_identity = str(path)
                text = _pdf_text(path)
        if not text or source_identity in scanned:
            continue
        scanned.add(source_identity)
        for page_number, page_text in enumerate(text.split("\f"), start=1):
            for hit in mine_addresses_from_text(page_text):
                candidates.append({
                    "address": hit["address"],
                    "provenance": {
                        "source": "document_text",
                        "sourceDocumentId": archive_id,
                        "pageNumber": page_number,
                        "documentFileName": doc.get("originalFileName"),
                        "documentType": doc.get("documentType"),
                        "excerpt": hit["excerpt"],
                    },
                })
        if candidates and not representative_only:
            break  # preserve the regular intake behavior

    if representative_only:
        def site_identity(address: str) -> str:
            return re.sub(r"^서울(?:특별시|시)\s", "서울 ", address)

        if title_dong:
            candidates = [item for item in candidates if item["address"].rsplit(" ", 2)[-2] == title_dong]
        classified_sites = {
            site_identity(item["address"]) for item in candidates
            if item["provenance"]["documentType"] in _REPRESENTATIVE_DOCUMENT_TYPES
        }
        # An older PDF mislabeled as Excel needs either a matching explicit
        # project neighborhood or the same site in a correctly classified PDF.
        candidates = [
            item for item in candidates if title_dong or site_identity(item["address"]) in classified_sites
        ]
        unique = {site_identity(item["address"]) for item in candidates}
        return candidates[0] if len(unique) == 1 else None

    if not candidates and root is not None and root.exists():
        # Fallback: any archived PDF not tracked in source_documents metadata.
        for path in sorted(root.glob("*.pdf")):
            if str(path) in scanned:
                continue
            for hit in mine_addresses_from_text(_pdf_text(path)):
                candidates.append(
                    {
                        "address": hit["address"],
                        "provenance": {
                            "source": "document_text",
                            "documentFileName": path.name,
                            "excerpt": hit["excerpt"],
                        },
                    }
                )
            if candidates:
                break

    return candidates[0] if candidates else None

import base64
from copy import deepcopy
from hashlib import sha256
import re

import fitz
import pytest

from agents.report_export_agent import ReportExportAgent
from db.repositories.report_repository import ReportRepository
from use_cases import report_pdf_candidate as candidate


def draft(*, amount="12,345"):
    report = {
        "title": "PF 심사 검토",
        "template": "pf-review-v1",
        "qualityChecks": {"actualSectionCount": 1, "expectedSectionCount": 1, "isComplete": True},
        "sectionOrder": [{"key": "draws", "title": "인출 기록", "index": 1}],
        "sections": {
            "draws": f"요청액 {amount}원 / Report ID: 보존하는 본문",
        },
    }
    return ReportRepository({}, lambda: None).create("project-a", report, "# PF 결재 근거", run_id="run-a")


def stored_export(record, rendered=None):
    return {
        **(rendered if rendered is not None else candidate.render_report_pdf_candidate(record)),
        "export_id": "export-a",
        "report_id": record["report_id"],
        "project_id": record["project_id"],
        "version": record["version"],
        "report_content_sha256": record["metadata"]["content_sha256"],
    }


@pytest.fixture(autouse=True)
def isolated_pdf_qa(monkeypatch, tmp_path):
    monkeypatch.setenv("REALYTICS_RUNTIME_DIR", str(tmp_path))


def test_saved_pdf_keeps_real_id_but_comparison_ignores_only_header_identity(monkeypatch):
    first = draft()
    second = {**draft(), "version": 21}
    first_export = stored_export(first)
    second_export = stored_export(second)
    first_layout = candidate.verify_report_pdf_candidate(first, first_export)
    second_layout = candidate.verify_report_pdf_candidate(second, second_export)
    assert first["report_id"] != second["report_id"]
    assert first_layout["pdfSha256"] != second_layout["pdfSha256"]
    assert first_layout["baselineId"] == second_layout["baselineId"]
    assert first_layout["normalizedSha256"] == second_layout["normalizedSha256"]
    assert first_layout["pageHashes"] == second_layout["pageHashes"]

    def never_rerender(*args, **kwargs):
        pytest.fail("Reading a saved candidate should not rerender a PDF")

    monkeypatch.setattr(ReportExportAgent, "_render_pdf", never_rerender)
    downloaded = base64.b64decode(second_export["content"], validate=True)
    assert sha256(downloaded).hexdigest() == second_layout["pdfSha256"]
    assert candidate.verify_report_pdf_candidate(second, second_export) == second_layout
    with fitz.open(stream=downloaded, filetype="pdf") as pdf:
        text = re.sub(r"\s+", "", "".join(page.get_text() for page in pdf))
        final_page_text = re.sub(r"\s+", "", pdf[-1].get_text())
    assert f"ReportID:{second['report_id']}" in text
    assert "Version:21" in text
    assert "ReportID:보존하는본문" in text
    assert "결재기록은서버의보고서발행내역에서확인합니다." in final_page_text


def test_numeric_change_detected_even_when_the_layout_stays_on_the_same_page():
    first = candidate.render_report_pdf_candidate(draft())
    changed = candidate.render_report_pdf_candidate(draft(amount="12,346"))
    assert first["pdf_layout"]["pageCount"] == changed["pdf_layout"]["pageCount"]
    assert first["pdf_layout"]["pageHashes"] != changed["pdf_layout"]["pageHashes"]
    assert first["pdf_layout"]["baselineId"] != changed["pdf_layout"]["baselineId"]


def test_verify_detects_changed_report_export_or_layout():
    record = draft()
    exported = stored_export(record)
    for field_name, value in (
        ("export_id", ""), ("report_id", "other-report"), ("project_id", "other-project"),
        ("version", record["version"] + 1), ("report_content_sha256", "sha256:" + "1" * 64),
        ("content", exported["content"] + "!"), ("byte_size", exported["byte_size"] + 1),
        ("sha256", "3" * 64),
    ):
        with pytest.raises(ValueError):
            candidate.verify_report_pdf_candidate(record, {**exported, field_name: value})
    tampered = deepcopy(exported)
    tampered["pdf_layout"]["pageHashes"][0] = "3" * 64
    with pytest.raises(ValueError):
        candidate.verify_report_pdf_candidate(record, tampered)
    changed = deepcopy(record)
    changed["report"]["sections"]["draws"] = "다른 값"
    with pytest.raises(ValueError):
        candidate.verify_report_pdf_candidate(changed, exported)


def test_ordinary_pdf_export_is_not_an_official_candidate():
    record = draft()
    formal = candidate.render_report_pdf_candidate(record)
    ordinary = ReportExportAgent().export(record, "pdf")
    assert "pdf_layout" not in ordinary
    ordinary["pdf_layout"] = {**formal["pdf_layout"], "pdfSha256": ordinary["sha256"]}
    with pytest.raises(ValueError):
        candidate.verify_report_pdf_candidate(record, stored_export(record, ordinary))


def test_changed_numeric_body_is_rejected_even_with_updated_raw_digest():
    record = draft()
    exported = stored_export(record)
    pdf = base64.b64decode(exported["content"], validate=True)
    amount = "12,345".encode("utf-16-be").hex().upper().encode("ascii")
    assert pdf.count(amount) == 1
    changed = pdf.replace(amount, amount[:-2] + b"36")
    exported["content"] = base64.b64encode(changed).decode("ascii")
    exported["sha256"] = sha256(changed).hexdigest()
    exported["pdf_layout"]["pdfSha256"] = exported["sha256"]
    with pytest.raises(ValueError, match="비교 기준의 본문"):
        candidate.verify_report_pdf_candidate(record, exported)


def test_pinned_candidate_remains_readable_when_current_renderer_moves_forward(monkeypatch):
    record = draft()
    exported = stored_export(record)
    monkeypatch.setattr(candidate, "PDF_LAYOUT_RENDERER_VERSION", "realytics-pf-pdf-2")
    assert candidate.verify_report_pdf_candidate(record, exported)["rendererVersion"] == "realytics-pf-pdf-1"

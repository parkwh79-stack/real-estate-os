from base64 import b64decode
from copy import deepcopy
import json
from pathlib import Path
import re
from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree

import pytest
import fitz

from agents.report_agent import ReportAgent
from agents.report_export_agent import ReportExportAgent


def test_pdf_renderer_reads_korean_text_and_values_instead_of_fallback_glyphs():
    text = "원본 대조 입력과 분석용 사용자 가정: 사업수지!D11, 매출 165,596,965,012원"
    pdf = b64decode(ReportExportAgent().export({"title": "현금흐름 비교 검토 초안", "report_markdown": text}, "pdf")["content"])
    with fitz.open(stream=pdf, filetype="pdf") as document:
        rendered_text = "".join(page.get_text() for page in document)
        assert re.sub(r"\s+", "", text) in re.sub(r"\s+", "", rendered_text)
        for page in document:
            for x0, y0, x1, y1, *_ in page.get_text("blocks"):
                assert x0 >= 34 and x1 <= page.rect.width - 34
                assert y0 >= 34 and y1 <= page.rect.height - 34
            assert page.get_pixmap().width > 0


def _pdf_text_lines(pdf: bytes) -> list[str]:
    """Read the emitted text operators and check their declared PDF geometry."""
    page_width = float(re.search(rb"/MediaBox \[0 0 ([\d.]+) [\d.]+\]", pdf)[1])
    font_size = float(re.search(rb"/F1 ([\d.]+) Tf", pdf)[1])
    cid_width = float(re.search(rb"/DW ([\d.]+)", pdf)[1])
    # This exporter declares a uniform advance for every UCS-2 CID (/DW only).
    assert b"/W [" not in pdf
    lines = []
    for x, y, encoded in re.findall(rb"1 0 0 1 ([\d.]+) ([\d.]+) Tm <([0-9A-F]*)> Tj", pdf):
        raw = bytes.fromhex(encoded.decode("ascii"))
        advance = len(raw) / 2 * cid_width / 1000 * font_size
        assert float(x) >= 42
        assert float(x) + advance <= page_width - 42
        assert 42 <= float(y) <= 802
        lines.append(raw.decode("utf-16-be"))
    assert lines
    return lines


@pytest.mark.parametrize("text", [
    "월별 검토 계산은 비회전 대출과 만기 일시상환만 지원합니다. "
    "자기자본 투입과 이자 자본화 및 연체가산은 검토 대상에 포함하지 않습니다.",
    "원본 검증값: sha256:" + "0123456789abcdef" * 12,
    "검토 이유:\t금융조건 미확인\n두 번째 줄: " + "원본 확인\t" * 20,
])
def test_pdf_wraps_long_review_text_and_source_hash_inside_page_without_loss(text):
    record = {"title": "검토 초안", "report_id": "synthetic", "report_markdown": text}
    exported = ReportExportAgent().export(record, "pdf")
    lines = _pdf_text_lines(b64decode(exported["content"]))

    # Ignore only line-wrap whitespace; every substantive character must survive.
    assert re.sub(r"\s+", "", text) in re.sub(r"\s+", "", "".join(lines))


def test_pdf_preserves_text_after_unsupported_cid_characters():
    text = "필지 𠮷 지명, 🏢 사업지, ₩12,345원, ✕ 추가 검토 · 완료"
    record = {
        "title": "검토 초안",
        "report": {
            "sectionOrder": [{"key": "review", "title": "검토 근거", "index": 1}],
            "sections": {"review": text},
        },
    }
    agent = ReportExportAgent()
    pdf = b64decode(agent.export(record, "pdf")["content"])

    with fitz.open(stream=pdf, filetype="pdf") as document:
        rendered = re.sub(r"\s+", "", "".join(page.get_text() for page in document))
        expected = "필지 [U+20BB7] 지명, [U+1F3E2] 사업지, KRW 12,345원, [U+2715] 추가 검토 / 완료"
        assert re.sub(r"\s+", "", expected) in rendered
    assert text in agent.export(record, "markdown")["content"]
    assert text in json.loads(agent.export(record, "json")["content"])["report"]["sections"]["review"]


def test_pdf_preserves_all_long_review_lines_across_page_breaks():
    source_lines = [f"검토 항목 {i:03d}: " + "미확인 근거는 원본 자료 확인이 필요합니다. " * 5 for i in range(60)]
    record = {"title": "합성 다중 페이지 검토", "report_markdown": "\n".join(source_lines)}
    pdf = b64decode(ReportExportAgent().export(record, "pdf")["content"])
    lines = _pdf_text_lines(pdf)

    assert len(re.findall(rb"/Type /Page\b", pdf)) > 1
    assert re.sub(r"\s+", "", "".join(source_lines)) in re.sub(r"\s+", "", "".join(lines))


def test_standard_pf_report_pdf_keeps_all_sections_inside_page():
    fixture = Path(__file__).parents[1] / "data" / "fixtures" / "hana_pf_review_anonymized.json"
    report = ReportAgent().generate_structured_report(json.loads(fixture.read_text(encoding="utf-8")))
    pdf = b64decode(ReportExportAgent().export({"report": report}, "pdf")["content"])
    rendered = re.sub(r"\s+", "", "".join(_pdf_text_lines(pdf)))

    assert len(report["sectionOrder"]) == 20
    for section in report["sectionOrder"]:
        assert re.sub(r"\s+", "", section["title"]) in rendered


def test_saved_pod_findings_and_sources_are_present_in_every_output():
    findings = [{"message": f"저장된 보완사항 {i}", "podKey": pod, "reviewId": f"review-{i}",
                 "sourceArtifactKeys": [f"artifact-{i}"], "sourceLocators": [{"sheet": "원본", "cell": f"A{i}"}]}
                for i, pod in enumerate(["land_legal", "market_product", "cost_schedule", "feasibility_cashflow", "pf_credit", "public_policy"])]
    report = {"title": "동일 실행 검토", "sectionOrder": [{"key": "summary", "title": "저장된 결과", "index": 1}],
              "sections": {"summary": {"maxMinus": -123456789}},
              "paragraphEvidenceLinks": {"podReviewReadStatus": "loaded", "links": [{"podAiReviewFindings": findings}]}}
    record = {"report": report, "report_markdown": "STALE_MARKDOWN_MUST_NOT_LEAK"}
    agent = ReportExportAgent()
    outputs = [agent.export(record, format)["content"] for format in ["markdown", "html", "json"]]
    outputs.append("\n".join(_pdf_text_lines(b64decode(agent.export(record, "pdf")["content"]))))
    with ZipFile(BytesIO(b64decode(agent.export(record, "docx")["content"]))) as docx:
        tree = ElementTree.fromstring(docx.read("word/document.xml"))
        outputs.append("\n".join(tree.itertext()))
        assert "styles.xml" in docx.read("word/_rels/document.xml.rels").decode()
    for index, output in enumerate(outputs):
        assert ("-123456789" if index == 2 else "-123,456,789") in output
        assert "STALE_MARKDOWN_MUST_NOT_LEAK" not in output
        for i, finding in enumerate(findings):
            assert finding["podKey"] in output
            assert f"review-{i}" in output and f"artifact-{i}" in output
            assert f"A{i}" in output


def test_integrated_report_prints_verified_periods_and_keeps_complete_calculation():
    agent = ReportExportAgent()
    count = 185
    peak_index = 53
    rows = [{
        "monthIndex": index,
        "period": f"원본기간-{index:03}",
        "cashIn": {"totalPfDraw": index * 1000},
        "cashOut": {"sourceBreakdown": {"임의 검산 계정": index}},
        "cumulativeCashFlowBeforePfDraw": -1_234_567 if index == peak_index else 500,
        "netCashFlow": index - 50,
        "endingCash": index * 100,
        "sourceLocator": {"sheetName": "현금흐름", "cell": f"A{index + 33}"},
    } for index in range(count)]
    collections = [{"contract": index * 100_000, "interim": 0, "balance": 0} for index in range(count)]
    report = {
        "sectionOrder": [
            {"key": "summaryCashFlow", "title": "요약 현금흐름표", "index": 12},
            {"key": "salesPaymentSchedule", "title": "분양대금 납입 일정", "index": 10},
        ],
        "sections": {
            "summaryCashFlow": {"summary": {"maxMinus": -1_234_567, "maxMinusMonth": peak_index + 1},
                                "rows": rows},
            "salesPaymentSchedule": {"저장된 수금 결과": collections},
        },
    }
    evidence_records = [{
        "recordId": f"evidence-{index}", "recordType": "evidence", "value": {"원본전체내용": 500 + index},
        "sourceLocator": {"sourceName": "사업수지 원본.xlsx", "sheet": "사업수지", "cell": f"K{index + 69}"},
    } for index in range(12)]
    finding = {"findingId": "find-1", "podKey": "feasibility_cashflow", "severity": "high",
               "message": "토지비 대사 검토", "recommendedAction": "계약서 확인",
               "artifactBindingStatus": "matched",
               "sourceLocators": [{"sourceName": "토지 계약서.pdf", "pageNumber": 8}]}
    report["paragraphEvidenceLinks"] = {
        "podReviewReadStatus": "loaded",
        "links": [{"title": f"보고서 근거 {index:02}", "linkedRecords": evidence_records,
                   "sourceLocatorCoverage": {"linkedWithLocator": len(evidence_records)},
                   "podAiReviewFindings": [finding]} for index in range(20)],
    }
    legacy = {"report": deepcopy(report), "title": "상봉형 PF 검토"}
    old_pdf = b64decode(agent.export(legacy, "pdf")["content"])
    assert "원본기간-070" in "".join(_pdf_text_lines(old_pdf))
    report["integratedFeasibilityStatement"] = {
        "calculationRunId": "saved-sangbong-fixture", "basis": "archived_plan", "sections": [],
        "cashFlow": {"periodCount": count, "peakFundingNeedWon": 1_234_567},
    }
    record = {"report": report, "title": legacy["title"]}
    before = deepcopy(record)
    pdf = b64decode(agent.export(record, "pdf")["content"])
    html = agent.export(record, "html")["content"]
    markdown = agent.export(record, "markdown")["content"]
    rendered = "".join(_pdf_text_lines(pdf))
    with ZipFile(BytesIO(b64decode(agent.export(record, "docx")["content"]))) as docx:
        word = "".join(ElementTree.fromstring(docx.read("word/document.xml")).itertext())
    for text in (html, markdown, rendered, word):
        assert "원본기간-000" in text and "원본기간-053" in text and "원본기간-184" in text
        assert "현금흐름!A86" in text and "1,234,567" in text
        assert "원본기간-070" not in text and "임의 검산 계정" not in text
        assert "보고서 근거 19" in text
        assert "사업수지 원본.xlsx" in text and "사업수지!K69" in text
        assert "토지 계약서.pdf" in text and text.count("토지비 대사 검토") == 1
        assert "원본전체내용" not in text
    with fitz.open(stream=pdf, filetype="pdf") as compact, fitz.open(stream=old_pdf, filetype="pdf") as unabridged:
        assert compact.page_count <= 4
        assert unabridged.page_count > compact.page_count * 5
        assert all(page.get_pixmap().width > 0 for page in compact)
    assert json.loads(agent.export(record, "json")["content"])["report"] == report
    assert record == before
    assert b64decode(agent.export(legacy, "pdf")["content"]) == old_pdf

    # A mismatched peak ordinal is omitted, and arbitrary source buckets remain in JSON.
    report["sections"]["summaryCashFlow"]["summary"]["maxMinusMonth"] = 2
    report["sections"]["salesPaymentSchedule"]["저장된 수금 결과"] = [{"원본 수입": 12} for _ in rows]
    printed = agent.export(record, "markdown")["content"]
    assert "원본기간-001" not in printed and "원본기간-053" not in printed
    assert "주요 분양수금 기간" not in printed
    assert "원본 수입" in agent.export(record, "json")["content"]


def test_report_renders_captured_cash_flow_without_synthetic_scenario_or_engine_call(monkeypatch):
    from agents.scenario_engine_agent import ScenarioEngineAgent
    def forbidden(*args, **kwargs):
        raise AssertionError("Rendering must not execute a scenario")
    monkeypatch.setattr(ScenarioEngineAgent, "run_scenario_set", forbidden)
    result = {"summary": {"maxMinus": -42, "totalRevenue": 0}, "monthlyCashFlow": [{"month": 0, "netCashFlow": -42}]}
    data = {"cashFlowRunResult": result, "product_mix": [{"units": 5}], "pf_structure": [{"amount": 100}],
            "feasibility_input": {"total_revenue": 1000, "total_cost": 500}}
    structured = ReportAgent().generate_structured_report(data)
    assert structured["sections"]["summaryCashFlow"]["summary"] == result["summary"]
    assert structured["sections"]["summaryCashFlow"]["rows"] == result["monthlyCashFlow"]
    assert "maxMinus: -42" in ReportAgent().generate_report(data)

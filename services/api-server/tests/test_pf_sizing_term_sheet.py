from io import BytesIO
from zipfile import ZipFile

import fitz
import pytest

from use_cases.pf_sizing_term_sheet import build_pf_sizing_term_sheet, export_pf_sizing_term_sheet


@pytest.fixture
def main_draft():
    return build_pf_sizing_term_sheet(
        calculation_run_id="saved-cash-run",
        project_name="상봉",
        stage="main_pf",
        source_locator={"archiveId": "original", "sheetName": "현금흐름", "cell": "M240"},
        terms={
            "status": "covered_through_maturity",
            "basisMode": "replace_planned_pf",
            "principalWon": 118_145_000_000,
            "minimumCashWon": 5_000_000,
            "annualInterestRatePct": 5.575,
            "upfrontFeeRatePct": 0,
            "drawMonth": "2025-06",
            "availableFromMonth": "2025-06",
            "firstShortfallMonth": "2025-07",
            "maturityMonth": "2029-06",
            "minimumBaseCashWon": -100_000_000_000,
            "minimumProjectedCashWon": 5_000_000,
            "endingOutstandingPrincipalWon": 0,
            "archivedPfDrawWon": 118_000_000_000,
            "archivedPrincipalRepaidWon": 118_000_000_000,
            "recordedPlanMinCashWon": 6_100_000,
        },
    )


def test_replacement_draft_keeps_verified_origin_and_analysis_scope(main_draft):
    assert main_draft["status"] == "draft"
    assert main_draft["analysisOnly"] is True
    assert main_draft["reportEligible"] is False
    assert main_draft["basis"] == {
        "calculationRunId": "saved-cash-run",
        "mode": "replace_planned_pf",
        "sourceLocator": {"archiveId": "original", "sheetName": "현금흐름", "cell": "M240"},
        "sourceDisplay": "현금흐름!M240",
    }
    rows = {row["label"]: row["value"] for row in main_draft["rows"]}
    assert rows["재산정 대출 필요액"] == "118,145,000,000원"
    assert rows["조달 후 최저 월말 잔액"] == "5,000,000원"
    assert rows["원본 계획 최저 월말 잔액"] == "6,100,000원"
    assert rows["기준에서 제외한 원본 PF 인출"] == "118,000,000,000원"
    assert rows["연이율 가정"] == "5.575%"
    assert rows["취급수수료율 가정"] == "0%"
    assert rows["모형 상환 원금"] == rows["재산정 대출 필요액"]
    assert rows["모형 종료 시 미상환 원금"] == "0원"
    assert "원본 이자" in main_draft["markdown"]
    assert "책임준공" in main_draft["markdown"]


@pytest.mark.parametrize("fmt", ["markdown", "pdf", "docx"])
def test_download_contains_preview_values(main_draft, fmt):
    content, content_type, file_name = export_pf_sizing_term_sheet(main_draft, fmt)
    assert file_name.startswith("pf-funding-draft-main-pf.")
    if fmt == "markdown":
        assert content_type.startswith("text/markdown")
        assert content.decode("utf-8") == main_draft["markdown"]
        visible = content.decode("utf-8")
    elif fmt == "pdf":
        assert content_type == "application/pdf"
        with fitz.open(stream=content, filetype="pdf") as pdf:
            visible = "".join(page.get_text() for page in pdf)
    else:
        assert content_type.endswith("wordprocessingml.document")
        with ZipFile(BytesIO(content)) as word:
            visible = word.read("word/document.xml").decode("utf-8")
    for value in (
        "본PF 조달 계획 재산정 거래조건서 초안",
        "118,145,000,000원", "5.575%", "2025-06", "2029-06", "확정 금리",
        "saved-cash-run", "현금흐름!M240",
    ):
        assert "".join(value.split()) in "".join(visible.split())


def test_infeasible_bridge_keeps_cost_and_maturity_unconfirmed():
    bridge = build_pf_sizing_term_sheet(
        calculation_run_id="saved-cash-run",
        project_name="상봉",
        stage="bridge",
        terms={
            "status": "infeasible",
            "firstShortfallMonth": "2025-06",
            "firstUncoveredMonth": "2025-06",
            "principalWon": None,
            "minimumCashWon": 0,
            "annualInterestRatePct": None,
            "upfrontFeeRatePct": None,
        },
    )
    rows = {row["label"]: row["value"] for row in bridge["rows"]}
    assert bridge["basis"]["mode"] == "supplemental"
    assert rows["검토한 대출 원금"] == "미산정"
    assert rows["반영 후 최초 목표 미달월"] == "2025-06"
    assert "미입력" in rows["연이율 가정"]
    assert "미입력" in rows["만기월 가정"]
    assert "대환 조건" in bridge["markdown"]
    assert "책임준공" not in bridge["markdown"]
    with pytest.raises(ValueError, match="내려받을"):
        export_pf_sizing_term_sheet(bridge, "xlsx")

@pytest.mark.parametrize("fmt", ["markdown", "pdf", "docx"])
def test_dual_term_sheet_exports_exact_case_rows_and_expense_evidence(fmt):
    from test_pf_sizing_workbook import _comparison_record
    from use_cases.pf_sizing_term_sheet import pf_comparison_document

    draft = _comparison_record()["resultSnapshot"]["termSheet"]
    document = pf_comparison_document(draft)
    assert draft["status"] == "draft" and not draft["reportEligible"]
    assert "일시·분할" in draft["title"]
    assert document["사업비 분류"][1] == "필수사업비 · 500원"
    assert document["필수사업비 집행용도와 근거"] == ["토지비 · 500원 · =1+1 · 사업수지!M12:S12"]
    assert draft["comparisonRows"][4]["singleDraw"] == "1회"
    assert draft["comparisonRows"][4]["stagedDraw"] == "2회"
    assert any(row["plan"] == "필요월 분할 인출" and row["month"] == "2025-05" for row in draft["scheduleRows"])

    data, _, _ = export_pf_sizing_term_sheet(draft, fmt)
    if fmt == "markdown":
        assert data.decode("utf-8") == draft["markdown"]
        visible = draft["markdown"]
    elif fmt == "pdf":
        with fitz.open(stream=data, filetype="pdf") as pdf:
            visible = "".join(page.get_text() for page in pdf)
    else:
        with ZipFile(BytesIO(data)) as word:
            visible = word.read("word/document.xml").decode("utf-8")
    visible = "".join(visible.split())
    for label in ("운영 가용 현금", "사업수지!M12:S12", "필수사업비", "인출안 비교",
                  "약정 한도에 적용", "필요월 분할 인출", "2025-05", "거래조건서 초안"):
        assert "".join(label.split()) in visible

from io import BytesIO

from openpyxl import load_workbook
import pytest

from core.pf_liquidity_sizing import size_incremental_pf
from use_cases.pf_sizing_workbook import export_pf_sizing_workbook


def _record(*, available_from_month=None, annual_interest_rate_pct=12):
    sizing = size_incremental_pf(
        [("2025-03", 150), ("2025-04", -100), ("2025-05", -110), ("2025-06", 200)],
        available_from_month=available_from_month,
        minimum_cash_won=25,
        maturity_month="2025-06",
        annual_interest_rate_pct=annual_interest_rate_pct,
        upfront_fee_rate_pct=2,
    )
    return {
        "calculationRunId": "sizing-run",
        "engineKey": "pf_liquidity_sizing",
        "inputSnapshot": {
            "parentCalculationRunId": "cash-launch",
            "parentFinancialInputHash": "source-hash",
            "basisMode": "replace_planned_pf",
            "stage": "main_pf",
            "annualInterestRatePct": str(annual_interest_rate_pct),
            "upfrontFeeRatePct": "2",
        },
        "resultSnapshot": {
            "sizing": sizing,
            "baseline": {
                "recordedPlanMinCashWon": 30,
                "archivedPfDrawWon": 10_000,
                "archivedPrincipalRepaidWon": 9_000,
                "sourceLocator": {
                    "documentName": "=1+1", "sheetName": "2. 캐쉬_분양률100%", "cell": "M240",
                },
            },
        },
    }


def test_saved_pf_sizing_workbook_points_to_same_monthly_cash_and_source():
    record = _record()
    run = record["resultSnapshot"]["sizing"]
    run["monthly"][1]["sourceCell"] = "M240"
    workbook = load_workbook(BytesIO(export_pf_sizing_workbook(record)))
    summary, rows = workbook["PF 검토"], workbook["월별 PF 검산"]
    assert summary["B4"].value == record["calculationRunId"]
    assert (summary["B5"].value, summary["B6"].value) == ("cash-launch", "source-hash")
    assert summary["B10"].value == "2025-06"
    assert summary["B14"].value == run["drawMonth"] == "2025-04"
    assert summary["B15"].value == run["principalWon"] == 140
    assert summary["B18"].value == "=MIN('월별 PF 검산'!I2:I5)"
    assert summary["B20"].value == '=COUNTIF(\'월별 PF 검산\'!L2:L5,"<>0")'
    assert summary["B27"].value == "=1+1 · 2. 캐쉬_분양률100% · M240"
    assert summary["B27"].data_type == "s"
    assert workbook.calculation.fullCalcOnLoad is True
    assert workbook.calculation.calcMode == "auto"
    assert rows.freeze_panes == "B2"
    assert rows["M3"].value == "M240"
    for index, item in enumerate(run["monthly"], start=2):
        assert rows[f"A{index}"].value == item["month"]
        assert rows[f"B{index}"].value == item["baseClosingCashWon"]
        assert rows[f"C{index}"].value == f'=IF(A{index}=\'PF 검토\'!$B$14,N(\'PF 검토\'!$B$15),0)'
        assert (rows[f"D{index}"].value, rows[f"E{index}"].value) == (item["feeWon"], item["interestWon"])
        assert rows[f"G{index}"].value == f"=C{index}-SUM(D{index}:F{index})"
        assert rows[f"I{index}"].value == f"=SUM(B{index},H{index})"
        assert rows[f"J{index}"].value == f"=MAX(0,'PF 검토'!$B$13-I{index})"
        assert rows[f"K{index}"].value == item["projectedClosingCashWon"]
        assert rows[f"L{index}"].value == f"=I{index}-K{index}"


@pytest.mark.parametrize("available_from_month", ["2025-06", None])
def test_indicative_funding_term_blanks_and_late_availability_are_preserved(available_from_month):
    record = _record(available_from_month=available_from_month, annual_interest_rate_pct=0)
    record["inputSnapshot"].update(basisMode="supplemental", annualInterestRatePct=None, upfrontFeeRatePct=None)
    workbook = load_workbook(BytesIO(export_pf_sizing_workbook(record)))
    summary = workbook["PF 검토"]
    assert summary["B8"].value == "원본 조달 유지 · 추가 조달 검토"
    assert summary["B9"].value == available_from_month
    assert summary["B11"].value is None
    assert summary["B12"].value is None
    if available_from_month:
        assert summary["B14"].value is None
        assert summary["B15"].value is None
        assert summary["B16"].value == "현금 부족 또는 상환 검토 필요"

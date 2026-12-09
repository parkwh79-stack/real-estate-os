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

def _comparison_record():
    record = _record()
    from core.pf_liquidity_sizing import compare_pf_draw_strategies
    from use_cases.pf_sizing_term_sheet import build_pf_sizing_term_sheet

    comparison = compare_pf_draw_strategies(
        [("2025-03", 150), ("2025-04", -100), ("2025-05", -160), ("2025-06", 100)],
        annual_interest_rate_pct="4.5", upfront_fee_rate_pct="2", minimum_cash_won=25,
        maturity_month="2025-06", interest_timing="closing",
        restricted_balances={"2025-03": 0, "2025-04": 0, "2025-05": 0, "2025-06": 100},
    )
    comparison.update(cashBasis="operating_cash_excluding_restricted_reserve", reserve={
        "requiredReserveWon": 25, "fixedMinimumCashWon": 10, "essentialCostWon": 500,
        "percentOfEssentialCost": "5", "essentialCostReserveWon": 25,
    })
    record["resultSnapshot"].update(comparison=comparison, sizing=comparison["singleDraw"])
    source = {"documentName": "=1+1", "sheetName": "사업수지", "range": "M12:S12"}
    source_terms = {
        "status": "workbook_plan", "annualInterestRatePct": {"value": "4.5", "sourceLocator": source},
        "feeItems": [{"label": "약정 수수료", "ratePct": "1", "basis": "committed_principal",
                      "plannedAmountWon": 120, "plannedPaymentMonth": "2025-06", "sourceLocator": source}],
        "repaymentItems": [{"month": "2025-06", "amountWon": 900, "sourceLocator": source}],
        "lastRepaymentMonth": "2025-06",
    }
    costs = {
        "totalPaymentsWon": 600,
        "categoryTotalsWon": {"essential": 500, "unclassified": 100},
        "items": [{"category": "essential", "label": "토지비", "grossPaymentsWon": 510,
                   "refundsWon": 10, "netPaymentsWon": 500, "sourceLocator": source}],
    }
    terms = {
        **comparison["singleDraw"], "annualInterestRatePct": "4.5", "upfrontFeeRatePct": "2",
        "basisMode": "supplemental",
    }
    record["resultSnapshot"].update(costUses=costs, sourceTerms=source_terms, termSheet=build_pf_sizing_term_sheet(
        calculation_run_id="cash-launch", project_name="샘플", stage="main_pf", terms=terms,
        comparison=comparison, cost_breakdown=costs, term_evidence=source_terms,
    ))
    return record


def test_dual_workbook_reconciles_same_saved_cash_and_reserve_in_each_case():
    record = _comparison_record()
    comparison = record["resultSnapshot"]["comparison"]
    assert comparison["stagedDraw"]["drawCount"] > comparison["singleDraw"]["drawCount"]
    assert comparison["stagedDraw"]["totalRestrictedReserveUsedWon"] > 0
    workbook = load_workbook(BytesIO(export_pf_sizing_workbook(record)))
    assert workbook.sheetnames == ["PF 인출 비교", "일시 인출 월별", "분할 인출 월별", "사업비·원본 금융조건"]
    summary, evidence = workbook.worksheets[0], workbook.worksheets[3]
    assert summary["B3"].value == "운영 가용 현금 · 제한 예치금 제외"
    assert summary["B13"].value == 25
    assert summary["B18"].value == "=SUM('일시 인출 월별'!C2:C5)"
    assert summary["C24"].value == "=MIN('분할 인출 월별'!I2:I5)"
    assert summary["C30"].value.endswith('+COUNTIF(\'분할 인출 월별\'!Y2:Y5,"<>0")')
    for sheet, key in zip(workbook.worksheets[1:3], ("singleDraw", "stagedDraw"), strict=True):
        for index, period in enumerate(comparison[key]["monthly"], 2):
            assert sheet[f"N{index}"].value == period["drawWon"]
            assert sheet[f"O{index}"].value == period["principalRepaidWon"]
            assert sheet[f"I{index}"].value == f"=SUM(B{index},H{index},U{index})"
            assert sheet[f"K{index}"].value == period["projectedClosingCashWon"]
            assert sheet[f"T{index}"].value == period["restrictedReservePaidWon"]
            assert sheet[f"X{index}"].value == period["projectedCombinedCashWon"]
            assert sheet[f"Q{index}"].value == period["closingPrincipalWon"]
            assert sheet[f"AA{index}"].value == f"=MAX(0,Z{index}-F{index})"
    assert evidence["A5"].value == "필수사업비"
    assert evidence["B5"].value == 500
    assert evidence["F12"].value == "=1+1 · 사업수지!M12:S12"
    assert evidence["F12"].data_type == "s"

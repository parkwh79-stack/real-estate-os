"""Discount verified private-home receipts in a saved general-sale plan."""
from decimal import Decimal
from re import match

from agents.cash_flow_engine import run_cash_flow_engine
from core.calculations import calculate_cashflow_max_minus_details
from core.captured_workbook_sales import private_housing_receipt_rows
from core.financial_input_validation import FinancialInputError
from domains.feasibility.numeric import excel_round_int
from use_cases.cash_flow_comparison import run_issues
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.cashflow_workbook_edits import EDIT_KEY
from use_cases.statutory_cost_selection import statutory_cost_calendar_base_month


SOURCE_BASIS = "captured_private_housing_price_discount"
DISCOUNT_RATES = ("0", "0.10", "0.20")
NOTE = (
    "원본 전량 분양계획 중 민간 공동주택 수금(현금흐름 123행)의 단가만 낮췄습니다. "
    "다른 수입, 비용, 기초 잔액, PF·자기자본 납입, 이자와 상환은 선택한 기준 계산의 같은 달력 월 값을 유지합니다. "
    "최소 EXIT를 산정하려면 금융 약정의 원금·우선 비용과 계약금·중도금·잔금별 상환 배분 근거를 확인하세요."
)


def calculate_captured_sale_discount(cash_flow_run: dict, base_request: dict) -> dict:
    """Reconcile the verified replay before changing the one eligible receipt."""
    def unavailable(message: str) -> FinancialInputError:
        return FinancialInputError(message, code="captured_sale_discount_basis_unavailable")

    capture = base_request.get("capturedWorkbookCashFlow") or {}
    saved = cash_flow_run.get("resultSnapshot") or {}
    if (
        run_issues(cash_flow_run)
        or capture.get("sourceProfile") != "sangbong-sale-feasibility"
        or not statutory_cost_calendar_base_month(base_request)
        or saved.get("sourceBasis") != "captured_workbook_cash_flow"
        or any(base_request.get(key) for key in ("approvedSalePriceSelection", "statutoryCostSelection"))
    ):
        raise unavailable("등록된 상봉 일반분양 원본의 달력 기준 저장 계산을 선택해 주세요.")
    if any(
        change["field"] == "receiptsWon" and (not change.get("key") or change["key"].startswith("row_123_"))
        for review in base_request.get(EDIT_KEY, []) for change in review["changes"]
    ):
        raise unavailable("합계 수입이나 공동주택 수금 123행에 변경이 적용됐습니다. 해당 수금 근거가 유지된 기준 계산을 선택해 주세요.")
    replay = run_cash_flow_engine(base_request)
    if replay["monthlyCashFlow"] != saved["monthlyCashFlow"] or replay["summary"] != saved.get("summary"):
        raise unavailable("보관한 월별 거래와 원본 재계산이 일치하지 않습니다. 원본 계산을 다시 저장해 주세요.")

    months = saved["monthlyCashFlow"]
    try:
        receipts = private_housing_receipt_rows(months)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise unavailable("민간 공동주택 수금 123행을 확인하세요. 중복·환급·역거래가 있으면 먼저 대사해야 합니다.") from exc

    source_cells = []
    for month, (_, receipt) in zip(months, receipts, strict=True):
        locator = month.get("sourceLocator") or {}
        column = match(r"^[A-Z]+", str(locator.get("cell") or ""))
        if receipt and (column is None or not locator.get("sheetName")):
            raise unavailable("공동주택 수금의 원본 시트와 월별 셀을 확인하세요.")
        source_cells.append({
            "sheetName": locator["sheetName"], "cell": column[0] + "123",
            "sourceFileHash": capture["originalFileHash"],
        } if receipt else None)

    baseline_total = sum(amount for _, amount in receipts)
    results = []
    for discount in map(Decimal, DISCOUNT_RATES):
        flows, rows, total_reduction = [], [], 0
        for month, source_cell, (_, receipt) in zip(months, source_cells, receipts, strict=True):
            adjusted_receipt = excel_round_int(receipt * (1 - discount))
            reduction = receipt - adjusted_receipt
            total_reduction += reduction
            flows.append(month["netCashFlowBeforeAllFinancing"] - reduction)
            rows.append({
                "period": month["period"],
                "originalHousingReceiptsWon": receipt, "discountedHousingReceiptsWon": adjusted_receipt,
                "receiptReductionWon": reduction,
                "endingCashWon": month["endingCash"] - total_reduction,
                "netCashFlowBeforeAllFinancingWon": flows[-1],
                **({"sourceLocator": source_cell} if source_cell else {}),
            })
        peak = calculate_cashflow_max_minus_details(flows)
        results.append({
            "key": f"housing-discount-{int(discount * 100)}",
            "name": "원본 계획" if not discount else f"민간 주택 {discount:.0%} 할인",
            "discountRate": float(discount), "saleRate": 1.0,
            "baselineHousingReceiptsWon": baseline_total,
            "discountedHousingReceiptsWon": baseline_total - total_reduction,
            "receiptReductionWon": total_reduction,
            "peakFundingNeedWon": abs(peak["max_minus"]),
            "endingCashWon": rows[-1]["endingCashWon"],
            "exitThreshold": {"status": "unavailable", "reason": "confirmed_repayment_basis_required"},
            "seniorRecoveryRatio": None,
            "monthlyResults": rows,
        })
    return {
        "analysisType": "captured_private_housing_discount_stress_v1",
        "sourceBasis": SOURCE_BASIS,
        "baseFinancialInputHash": financial_input_hash(base_request),
        "sourceFileHash": capture["originalFileHash"],
        "sourceSheet": months[0]["sourceLocator"]["sheetName"],
        "sourceRow": 123,
        "analysisOnly": True,
        "reportEligible": False,
        "scenarioCount": len(results),
        "scenarios": results,
        "reportFragment": NOTE,
    }

"""Present saved stress results tied to their captured cash-flow calculation."""
from math import isfinite

from use_cases.cash_flow_dependencies import financial_input_hash


SECTION = "discountStressSensitivity"
TITLE = "할인 민감도와 최소 EXIT 분양률"
BASIS_NOTE = (
    "최소 EXIT 분양률은 PF 원금과 시나리오 금융비용을 할인 후 전량 분양매출로 나눈 회수 기준입니다. "
    "분양대금 전액을 상환에 쓸 수 있는 경우이며, 수금 시점·변제 배분·미분양 담보 회수는 별도 검토합니다."
)
REASONS = {
    "saved_cash_flow_basis_required": "기준 현금흐름 미연결",
    "funding_policy_unsupported": "원본 또는 월별 금융 방식 미지원",
    "positive_full_sales_required": "할인 후 전량 분양매출 확인 필요",
    "finance_cost_required": "금융비용 확인 필요",
    "pf_principal_required": "PF 원금 확인 필요",
    "threshold_amount_unavailable": "금액 확인 필요",
    "confirmed_repayment_basis_required": "대출 약정과 분양대금 상환 배분 확인 필요",
}


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _stress_rows(result: dict) -> bool:
    rows = result.get("scenarios")
    return isinstance(rows, list) and bool(rows) and all(
        isinstance(row, dict) and isinstance(row.get("key"), str)
        and _finite(row.get("discountRate")) and _finite(row.get("saleRate"))
        and isinstance(threshold := row.get("exitThreshold"), dict)
        and (
            (threshold.get("status") == "calculated" and _finite(threshold.get("minimumSaleRate")))
            or (threshold.get("status") == "unavailable" and threshold.get("minimumSaleRate") is None)
        )
        for row in rows
    )


def discount_stress_reference(run: dict) -> dict:
    """Validate the saved child's financial snapshot before offering it in a report."""
    source, result = run["inputSnapshot"], run["resultSnapshot"]
    locator = run.get("sourceLocator") or {}
    parent, digest = source.get("parentCalculationRunId"), source.get("financialInputHash")
    base = source.get("baseCashFlowRequest")
    if (
        not isinstance(parent, str) or not parent
        or not isinstance(base, dict) or financial_input_hash(base) != digest
        or run.get("financialInputHash") != digest or result.get("baseFinancialInputHash") != digest
        or locator.get("parentCalculationRunId") != parent or locator.get("financialInputHash") != digest
        or not _stress_rows(result)
    ):
        raise ValueError("기준 현금흐름과 최소 EXIT가 보관된 스트레스 계산을 선택해 주세요.")
    return {"parentCalculationRunId": parent, "financialInputHash": digest}


def validate_discount_stress_basis(cash_flow_run: dict | None, stress_run: dict | None) -> None:
    if stress_run is None:
        return
    reference = discount_stress_reference(stress_run)
    if cash_flow_run is not None:
        inputs = cash_flow_run["inputSnapshot"]
        request = {key: value for key, value in inputs.items() if key != "financialInputHash"}
        digest = cash_flow_run.get("financialInputHash") or inputs.get("financialInputHash")
        if (
            reference["parentCalculationRunId"] == cash_flow_run["calculationRunId"]
            and reference["financialInputHash"] == digest
            and request == stress_run["inputSnapshot"]["baseCashFlowRequest"]
        ):
            return
    raise ValueError("할인 스트레스와 같은 기준 현금흐름 계산을 선택해 주세요.")


def discount_stress_section(result: dict, *, parent_id: str, financial_hash: str,
                            calculation_id: str | None = None) -> dict | None:
    if result.get("baseFinancialInputHash") != financial_hash or not _stress_rows(result):
        return None
    if result.get("sourceBasis") == "captured_private_housing_price_discount":
        return {
            "기준 현금흐름 계산": parent_id,
            **({"할인 스트레스 계산": calculation_id} if calculation_id else {}),
            "원본 위치": f"{result['sourceSheet']}!{result['sourceRow']}행",
            "검토 기준": result["reportFragment"],
            "민감도 결과": [{
                "시나리오": row["name"],
                "할인율(소수)": row["discountRate"],
                "공동주택 수금(원)": row["discountedHousingReceiptsWon"],
                "수금 감소(원)": row["receiptReductionWon"],
                "조달 전 최대 부족액(원)": row["peakFundingNeedWon"],
                "기말 잔액(원)": row["endingCashWon"],
                "최소 EXIT 상태": REASONS["confirmed_repayment_basis_required"],
            } for row in result["scenarios"]],
        }

    rows = []
    for row in result["scenarios"]:
        threshold = row["exitThreshold"]
        minimum = threshold.get("minimumSaleRate")
        state = (
            "전량 분양으로 부족" if minimum > 1 else "산출"
        ) if minimum is not None else REASONS.get(threshold.get("reason"), "미확인")
        rows.append({
            "시나리오": row.get("name") or row["key"],
            "할인율(소수)": row["discountRate"],
            "가정 분양률(소수)": row["saleRate"],
            "최소 EXIT 분양률(소수)": minimum,
            "최소 EXIT 상태": state,
            "사업 IRR(소수)": row.get("projectIrr"),
            "선순위 회수율(소수)": row.get("seniorRecoveryRatio"),
        })
    return {
        "기준 현금흐름 계산": parent_id,
        **({"할인 스트레스 계산": calculation_id} if calculation_id else {}),
        "검토 기준": BASIS_NOTE,
        "민감도 결과": rows,
    }

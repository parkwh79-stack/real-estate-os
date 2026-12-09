from __future__ import annotations

import math
from typing import Any, Dict, List, Tuple

from core.calculations import calculate_cashflow_max_minus_details
from core.financial_input_validation import FinancialInputError, require_finite_numbers
from core.schedule import schedule_month_indices
from core.reviewed_monthly_financing import ReviewedMonthlyFinancing, validate_monthly_financing_policy
from core.cash_flow_periods import (
    calculation_period_label, captured_period_basis, interest_calculation,
    is_source_sequence, period_basis, require_monthly_financing_period,
)

MAX_CASH_FLOW_HORIZON_MONTHS = 600
COST_SCHEDULE_BUCKET_ALIASES = {
    "landCost": ("landCost", "land_cost"),
    "constructionCost": ("constructionCost", "directConstructionCost", "construction_cost"),
    "financialCost": ("financialCost", "financeCost", "financial_cost"),
    "otherCost": ("otherCost", "indirectCost", "other_cost"),
}


def run_cash_flow_engine(request: Dict[str, Any]) -> Dict[str, Any]:
    """Run a deterministic baseline cash-flow analysis from CashFlowRunRequest."""
    require_finite_numbers(request, "cashFlow")
    period_basis(request)
    if request.get("mappingDiagnostics", {}).get("missingRevenueItems"):
        raise FinancialInputError("수입 항목 중 미확인 금액이 있습니다. 일부 합계를 전체 수입으로 계산하지 않습니다.",
                                  code="cash_flow_revenue_items_incomplete")
    if {"captured_cash_flow_source_inputs_changed_or_unbound", "captured_cash_flow_source_unavailable"} & set(request.get("mappingDiagnostics", {}).get("warnings", [])):
        raise FinancialInputError("원본 이후 변경된 입력입니다. 원본 자료를 다시 가져오거나 변경 입력의 현금흐름을 검토하세요.",
                                  code="captured_cash_flow_source_inputs_changed")
    if "capturedWorkbookCashFlow" in request:
        return _run_captured_workbook_cash_flow(request)
    monthly_policy = validate_monthly_financing_policy(request.get("monthlyFinancing"))
    if monthly_policy is not None:
        require_monthly_financing_period(request)
    financing = ReviewedMonthlyFinancing(request) if monthly_policy is not None else None
    months = _project_month_count(request)
    sales_schedule = _sales_collection_schedule(request, months)
    if financing is not None and not math.isclose(
        sum(sum(row.values()) for row in sales_schedule), _total_revenue(request), rel_tol=1e-9, abs_tol=1e-6
    ):
        raise FinancialInputError(
            "월별 수금 합계와 총매출이 일치하지 않습니다. 원본의 수금 일정과 수정 매출을 대사해 주세요. "
            "잔여 미수금·미분양을 별도로 남기는 계약은 현재 월별 금융 검토 방식에서 지원하지 않습니다.",
            code="monthly_financing_sales_total_mismatch",
        )
    cost_schedule, cost_schedule_provenance = _cost_schedule(request, months)
    declared_cost = _total_project_cost(request)
    scheduled_cost = sum(sum(row.values()) for row in cost_schedule)
    if declared_cost > 0 and not math.isclose(scheduled_cost, declared_cost, rel_tol=1e-9, abs_tol=1e-6):
        raise FinancialInputError(
            "cash_flow_cost_total_mismatch: monthly costs do not reconcile to totalProjectCost; "
            "a reviewed cost allocation is required.",
            code="cash_flow_cost_total_mismatch",
        )
    allocation_policy = _collection_allocation_policy(request)
    sales_schedule_provenance = _sales_schedule_provenance(request)
    tranche_limits = _tranche_limits(request)
    if financing is not None:
        tranche_limits = financing.tranches
    pf_limit = sum(tranche["remaining"] for tranche in tranche_limits)

    rows = []
    beginning_operating_cash = 0.0
    beginning_repayment_reserve = 0.0
    cumulative_before_pf = 0.0
    pre_pf_net_cashflows = []
    total_pf_draw = 0.0
    cumulative_sales_collection = 0.0
    first_operating_shortfall_period = None
    peak_operating_shortfall = 0.0
    total_revenue = _total_revenue(request)
    budget_financial_cost = sum(row.get("financialCost", 0.0) for row in cost_schedule)
    completion_month = schedule_month_indices(request.get("schedule")).get("completion", months) if financing else months

    for month_index in range(months + 1):
        period = calculation_period_label(request, month_index)
        sales_collection = sales_schedule[month_index] if month_index < len(sales_schedule) else {}
        cost_out = dict(cost_schedule[month_index]) if month_index < len(cost_schedule) else {}
        cash_in_before_pf = sum(sales_collection.values())
        cumulative_sales_collection += cash_in_before_pf
        cumulative_sales_rate = cumulative_sales_collection / total_revenue if total_revenue > 0 else 0.0
        sales_allocation = _allocate_sales_collection(
            sales_collection,
            month_index,
            completion_month,
            cumulative_sales_rate,
            allocation_policy,
        )
        financing_month = None
        if financing is not None:
            cost_out["financialCost"] = 0.0
            financing_month = financing.month(
                month_index, non_finance_cost=sum(cost_out.values()),
                operating_cash=beginning_operating_cash + sales_allocation["operating"],
                repayment_reserve=beginning_repayment_reserve + sales_allocation["repaymentReserve"],
            )
            cost_out["financialCost"] = financing_month["financialCost"]
        cash_out = sum(cost_out.values())
        pre_pf_net = cash_in_before_pf - cash_out
        cumulative_before_pf += pre_pf_net
        pre_pf_net_cashflows.append(pre_pf_net)

        required_draw = max(0.0, cash_out - beginning_operating_cash - sales_allocation["operating"])
        pf_draw_by_tranche = financing_month["drawByTranche"] if financing_month is not None else _draw_by_priority(required_draw, tranche_limits)
        pf_draw_total = sum(pf_draw_by_tranche.values())
        remaining_pf_limit = sum(tranche["remaining"] for tranche in tranche_limits)
        total_pf_draw += pf_draw_total

        ending_operating_cash = beginning_operating_cash + sales_allocation["operating"] + pf_draw_total - cash_out
        principal_repayment = financing_month["principalRepayment"] if financing_month is not None else 0.0
        ending_repayment_reserve = beginning_repayment_reserve + sales_allocation["repaymentReserve"] - principal_repayment
        ending_cash = ending_operating_cash + ending_repayment_reserve
        opening_unpaid = max(0.0, -beginning_operating_cash)
        closing_unpaid = max(0.0, -ending_operating_cash)
        if closing_unpaid > 1e-6 and first_operating_shortfall_period is None:
            first_operating_shortfall_period = month_index
        peak_operating_shortfall = max(peak_operating_shortfall, closing_unpaid)
        rows.append({
            "monthIndex": month_index,
            "period": period,
            "cashIn": {
                "salesCollection": sales_collection,
                "pfDraw": pf_draw_by_tranche,
                "totalPfDraw": pf_draw_total,
                "totalCashIn": cash_in_before_pf + pf_draw_total,
            },
            "cashOut": {
                **cost_out,
                "totalCashOut": cash_out,
            },
            "accounts": {
                "operatingAccountInflow": sales_allocation["operating"] + pf_draw_total,
                "repaymentReserveAccountInflow": sales_allocation["repaymentReserve"],
                "operatingAccountOutflow": cash_out,
                "repaymentReserveAccountOutflow": principal_repayment,
                "beginningOperatingCash": beginning_operating_cash,
                "endingOperatingCash": ending_operating_cash,
                "beginningRepaymentReserve": beginning_repayment_reserve,
                "endingRepaymentReserve": ending_repayment_reserve,
            },
            "netCashFlowBeforePfDraw": pre_pf_net,
            "operatingLiquidity": {
                "availableCashAtClose": max(0.0, ending_operating_cash),
                "openingUnfundedObligations": opening_unpaid,
                "closingUnfundedObligations": closing_unpaid,
            },
            "pfDrawRequired": required_draw,
            "netCashFlow": cash_in_before_pf + pf_draw_total - cash_out - principal_repayment,
            "beginningCash": beginning_operating_cash + beginning_repayment_reserve,
            "endingCash": ending_cash,
            "cumulativeCashFlowBeforePfDraw": cumulative_before_pf,
            "remainingPfLimit": remaining_pf_limit,
            "scheduleBasis": {
                "costSchedule": cost_schedule_provenance["sourceMode"],
                "collectionAllocation": allocation_policy["sourceMode"],
            },
        })
        if financing_month is not None:
            rows[-1]["monthlyFinancing"] = financing_month
            # Principal is a financing transfer, never a project expense.
            rows[-1]["loanRepayment"] = {row["trancheId"]: row["principalRepayment"]
                                              for row in financing_month["debtBalances"] if row["principalRepayment"] > 0}
        beginning_operating_cash = ending_operating_cash
        beginning_repayment_reserve = ending_repayment_reserve

    max_minus_details = calculate_cashflow_max_minus_details(pre_pf_net_cashflows)
    max_minus = max_minus_details["max_minus"]
    schedule_provenance = {
        "costSchedule": cost_schedule_provenance,
        "salesCollection": sales_schedule_provenance,
        "collectionAllocation": allocation_policy,
    }
    schedule_provenance["reportEligible"] = all(
        bool(item.get("reportEligible"))
        for item in (cost_schedule_provenance, sales_schedule_provenance, allocation_policy)
    )
    if is_source_sequence(request):
        schedule_provenance["periodBasis"] = {
            "sourceMode": "source_sequence_duration_unconfirmed", "reportEligible": False,
            "warnings": ["원본 순서와 실제 달력 월차의 연결이 미확인입니다."],
        }
        schedule_provenance["reportEligible"] = False
    if financing is not None:
        schedule_provenance["monthlyFinancing"] = {"sourceMode": "reviewed_analysis_policy", "reportEligible": False,
                                                   "policy": financing.policy, "warnings": ["monthly_financing_analysis_only"]}
        schedule_provenance["reportEligible"] = False
    risk_flags = _risk_flags(
        max_minus,
        pf_limit,
        total_pf_draw,
        sum(tranche["remaining"] for tranche in tranche_limits),
        schedule_provenance,
    )
    summary = {
        "projectId": request.get("project", {}).get("projectId"),
        "projectName": request.get("project", {}).get("projectName"),
        "totalRevenue": _total_revenue(request),
        "totalProjectCost": _total_project_cost(request),
        "pfLimit": pf_limit,
        "totalPfDraw": total_pf_draw,
        "undrawnPfLimit": sum(tranche["remaining"] for tranche in tranche_limits),
        "maxMinus": max_minus,
        "maxMinusMonth": max_minus_details["max_minus_month"],
        "requiredPfLimit": abs(max_minus),
        "endingOperatingCash": beginning_operating_cash,
        "endingRepaymentReserve": beginning_repayment_reserve,
        "endingCash": beginning_operating_cash + beginning_repayment_reserve,
        "endingAvailableOperatingCash": max(0.0, beginning_operating_cash),
        "endingUnfundedOperatingObligations": max(0.0, -beginning_operating_cash),
        "peakOperatingShortfall": peak_operating_shortfall,
        "firstOperatingShortfallPeriodIndex": first_operating_shortfall_period,
        "status": "funding_gap_covered" if abs(max_minus) <= pf_limit else "pf_limit_shortfall",
    }
    if first_operating_shortfall_period is not None:
        if summary["status"] == "funding_gap_covered":
            summary["status"] = "operating_cash_shortfall"
        risk_flags.append({
            "code": "OPERATING_CASH_SHORTFALL", "severity": "critical",
            "message": "상환용 제한현금을 제외한 가용자금으로 충당하지 못하는 운영 의무가 있습니다.",
        })
    result = {
        "analysisType": "realytics_cash_flow_engine_v1",
        "engineVersion": "cash_flow_engine-v3",
        "status": "completed",
        "dataStatus": "complete" if not request.get("mappingDiagnostics", {}).get("warnings") and schedule_provenance["reportEligible"] else "partial",
        "summary": summary,
        "monthlyCashFlow": rows,
        "pfDrawSchedule": _pf_draw_schedule(rows),
        "salesCollectionSchedule": sales_schedule,
        "riskFlags": risk_flags,
        "scheduleProvenance": schedule_provenance,
        "reportFragments": _report_fragments(summary, risk_flags, schedule_provenance),
        "sourceMetadata": request.get("sourceMetadata", {}),
    }
    captured_period = captured_period_basis(request, rows, monthly_financing=financing is not None)
    if captured_period is not None:
        captured_period["interestCalculation"] = interest_calculation(rows, monthly_financing=financing is not None)
        result["periodBasis"] = captured_period
    if financing is not None:
        finance_summary = financing.summary(budget_financial_cost=budget_financial_cost, budget_project_cost=scheduled_cost)
        actual_cost = sum(row["cashOut"]["totalCashOut"] for row in rows)
        finance_summary["costReconciliationDifference"] = actual_cost - finance_summary["calculatedTotalProjectCost"]
        finance_summary["endingUnfundedOperatingCost"] = max(0.0, -beginning_operating_cash)
        finance_summary["peakUnfundedOperatingCost"] = max(row["monthlyFinancing"]["unfundedOperatingCost"] for row in rows)
        finance_summary["overdueDebt"] = rows[-1]["monthlyFinancing"]["overdueDebt"]
        finance_summary["availableDrawCapacity"] = rows[-1]["monthlyFinancing"]["availableDrawCapacity"]
        finance_summary["expiredUndrawnCommitment"] = rows[-1]["monthlyFinancing"]["expiredUndrawnCommitment"]
        finance_summary["reconciliation"] = {key: value for key, value in finance_summary.items()
                                              if isinstance(value, (int, float)) and not isinstance(value, bool)}
        summary.update(totalProjectCost=actual_cost, outstandingDebt=finance_summary["outstandingDebt"],
                       totalPrincipalRepaid=finance_summary["totalPrincipalRepaid"],
                       unfundedOperatingCost=finance_summary["endingUnfundedOperatingCost"],
                       overdueDebt=finance_summary["overdueDebt"],
                       financialCost=finance_summary["calculatedFinancialCost"],
                       developmentProfit=summary["totalRevenue"] - actual_cost)
        if finance_summary["peakUnfundedOperatingCost"] > 1e-6 or finance_summary["outstandingDebt"] > 1e-6:
            summary["status"] = "monthly_financing_shortfall"
        if finance_summary["overdueDebt"] > 1e-6:
            risk_flags.append({"code": "MONTHLY_DEBT_UNREPAID", "severity": "critical", "message": "만기 이후 미상환 원금이 남아 있습니다."})
        if finance_summary["peakUnfundedOperatingCost"] > 1e-6:
            risk_flags.append({"code": "MONTHLY_OPERATING_COST_UNFUNDED", "severity": "critical", "message": "월별 운영·금융비용을 충당할 자금이 부족합니다."})
        result.update(monthlyFinancing=finance_summary, analysisOnly=True, reportEligible=False, dataStatus="partial")
        result["reportFragments"] = _report_fragments(summary, risk_flags, schedule_provenance)
    return result


def _run_captured_workbook_cash_flow(request: Dict[str, Any]) -> Dict[str, Any]:
    """Replay captured source transactions, without pricing or financing policy.

    This is an analysis of the workbook's saved plan.  It is neither a native
    Excel recalculation nor a newly underwritten PF structure.
    """
    from agents.cash_flow_mapper import captured_cash_flow_binding, captured_cash_flow_content_hash
    import re

    capture = request.get("capturedWorkbookCashFlow")
    def invalid(message: str) -> None:
        raise FinancialInputError(message, code="captured_cash_flow_source_invalid")

    if not isinstance(capture, dict) or capture.get("schemaVersion") != "captured-workbook-cash-flow-v1":
        invalid("원본 현금흐름 계약을 확인할 수 없습니다.")
    if capture.get("contentHash") != captured_cash_flow_content_hash(capture):
        invalid("보관된 원본 거래·출처·검산 결과가 변경되었습니다. 원본 자료를 다시 확인하세요.")
    if capture.get("bindingHash") != captured_cash_flow_binding(request):
        invalid("입력이 원본 현금흐름 이후 변경되었습니다. 변경 입력으로 다시 계산하거나 원본을 다시 검토하세요.")
    if request.get("monthlyFinancing") is not None:
        invalid("원본 현금흐름 재생과 신규 월별 금융 조건은 함께 계산할 수 없습니다.")
    if capture.get("sourceProfile") not in {"sangbong-sale-feasibility", "sangbong-private-rental-feasibility"}:
        invalid("지원하는 원본 현금흐름 프로필이 아닙니다.")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", str(capture.get("originalFileHash") or "")):
        invalid("원본 파일 해시가 없습니다.")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", str(capture.get("sourceFinancialInputHash") or "")):
        invalid("원본 입력 스냅샷 해시가 없습니다.")
    source_rows, checks = capture.get("rows"), capture.get("periodChecks")
    basis = request.get("periodBasis") or {}
    if not (isinstance(source_rows, list) and 1 <= len(source_rows) <= 240
            and isinstance(checks, list) and len(source_rows) == len(checks)
            and basis.get("kind") == "calendar_monthly"
            and len(basis.get("periods") or []) == len(source_rows)):
        invalid("원본 현금흐름의 기간과 검증 결과가 불완전합니다.")
    inflow_kinds = ("cash_in", "pf_draw", "equity_contribution", "other_financing_inflow")
    outflow_kinds = ("cash_out", "loan_repayment", "equity_recovery", "other_financing_outflow")
    totals = {key: 0.0 for key in (*inflow_kinds, *outflow_kinds)}
    rows, unlevered_flows, funded_cash, cumulative_project_cash = [], [], None, 0.0
    for index, (source, check) in enumerate(zip(source_rows, checks, strict=True)):
        if not isinstance(source, dict) or not isinstance(check, dict):
            invalid("원본 현금흐름 행이 올바르지 않습니다.")
        locator = source.get("source_locator") or {}
        period = basis["periods"][index]
        if not (source.get("month_index") == index == check.get("sourcePeriodIndex")
                and source.get("period") == period.get("label") and period.get("periodKind") == "monthly"
                and locator.get("complete") is True and locator.get("cell") and locator.get("sheetName")
                and locator.get("transactionRowPolicy") == "sangbong-cash-flow-map-v1"
                and check.get("passed") is True and check.get("cumulativePassed") is True):
            invalid("원본 현금흐름의 기간별 출처와 검증 상태를 확인하세요.")
        buckets = {}
        for kind in totals:
            values = source.get(kind) or {}
            if not isinstance(values, dict) or any(isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 for v in values.values()):
                invalid("원본 현금흐름 금액이 누락되었거나 올바르지 않습니다.")
            buckets[kind] = dict(values)
            totals[kind] += sum(values.values())
        amounts = {kind: sum(values.values()) for kind, values in buckets.items()}
        net = sum(amounts[kind] for kind in inflow_kinds) - sum(amounts[kind] for kind in outflow_kinds)
        if source.get("net_cash_flow") is None or not math.isclose(net, source["net_cash_flow"], rel_tol=0, abs_tol=1e-6):
            invalid("원본 거래 합계와 보관된 순현금흐름이 일치하지 않습니다.")
        if funded_cash is None:
            if source.get("cumulative_cash_flow") is None:
                invalid("원본 기초 현금 잔액을 확인할 수 없습니다.")
            funded_cash = source["cumulative_cash_flow"] - net
        beginning = funded_cash
        funded_cash += net
        if not math.isclose(funded_cash, source.get("cumulative_cash_flow", float("nan")), rel_tol=0, abs_tol=1e-6):
            invalid("원본 거래의 누적 잔액이 보관된 잔액과 일치하지 않습니다.")
        for mapped, original_key, bound_key in ((net, "sourceNetKrw", "roundingBoundKrw"),
                                                (funded_cash, "sourceBalanceKrw", "cumulativeRoundingBoundKrw")):
            original, bound = check.get(original_key), check.get(bound_key)
            if (isinstance(original, bool) or not isinstance(original, (int, float))
                    or isinstance(bound, bool) or not isinstance(bound, (int, float))
                    or bound < 0 or abs(mapped - original) > bound + 1e-6):
                invalid("원본 현금흐름 검산 오차가 보관된 원 단위 반올림 범위를 넘었습니다.")
        project_net = amounts["cash_in"] - amounts["cash_out"]
        cumulative_project_cash += project_net
        unlevered_flows.append(project_net)
        rows.append({
            "monthIndex": index, "period": source["period"],
            "cashIn": {"salesCollection": buckets["cash_in"], "pfDraw": buckets["pf_draw"],
                       "totalPfDraw": amounts["pf_draw"], "totalCashIn": sum(amounts[k] for k in inflow_kinds)},
            "cashOut": {"otherCost": amounts["cash_out"], "sourceBreakdown": buckets["cash_out"],
                        "totalCashOut": amounts["cash_out"]},
            "loanRepayment": buckets["loan_repayment"],
            "equityContribution": buckets["equity_contribution"], "equityRecovery": buckets["equity_recovery"],
            "otherFinancingInflow": buckets["other_financing_inflow"], "otherFinancingOutflow": buckets["other_financing_outflow"],
            "netCashFlowBeforePfDraw": project_net, "cumulativeCashFlowBeforePfDraw": cumulative_project_cash,
            "netCashFlowBeforeAllFinancing": project_net,
            "cumulativeCashFlowBeforeAllFinancing": cumulative_project_cash,
            "preFinancingBasis": "operating_receipts_minus_payments_before_debt_equity_and_deposits",
            "netCashFlow": net, "beginningCash": beginning, "endingCash": funded_cash,
            "remainingPfLimit": None, "sourceLocator": locator,
            "sourceBasis": "captured_workbook_cash_flow",
        })
    max_minus = calculate_cashflow_max_minus_details(unlevered_flows)
    summary = {
        "projectId": request.get("project", {}).get("projectId"),
        "projectName": request.get("project", {}).get("projectName"),
        "totalRevenue": totals["cash_in"], "totalProjectCost": totals["cash_out"],
        "businessDeclaredTotals": capture.get("businessDeclaredTotals") or {},
        "pfLimit": request.get("sourcesAndUses", {}).get("funding", {}).get("pfLoan"),
        "totalPfDraw": totals["pf_draw"], "totalPrincipalRepaid": totals["loan_repayment"],
        "totalEquityContribution": totals["equity_contribution"], "totalEquityRecovery": totals["equity_recovery"],
        "totalOtherFinancingInflow": totals["other_financing_inflow"], "totalOtherFinancingOutflow": totals["other_financing_outflow"],
        "undrawnPfLimit": None, "maxMinus": max_minus["max_minus"], "maxMinusMonth": max_minus["max_minus_month"],
        "requiredPfLimit": None, "peakUnfinancedOperatingRequirement": abs(max_minus["max_minus"]), "endingCash": funded_cash,
        "sourceFundedEndBalanceKrw": checks[-1]["sourceBalanceKrw"],
        "sourceFundedRoundingDifferenceKrw": funded_cash - checks[-1]["sourceBalanceKrw"],
        "status": "source_plan_replayed_review_required",
        "revenueBasis": "captured_operating_receipts_including_refunds_and_interest_recoveries; not_declared_business_sales",
        "costBasis": "captured_operating_payments; refundable_deposits_and_financing_transfers_excluded",
        "maxMinusBasis": "operating_receipts_minus_operating_payments_before_all_financing; not_funded_source_balance",
    }
    warnings = ["saved_excel_values_not_native_excel_recalculation", "source_plan_not_approved",
                "business_totals_and_cash_receipts_have_different_bases", *capture.get("warnings", [])]
    if any(item.get("passed") is not True for item in capture.get("sourceControls", [])):
        warnings.append("source_declared_total_differs_from_monthly_source_cells")
    provenance = {"sourceMode": "captured_workbook_cash_flow", "sourceFileHash": capture["originalFileHash"],
                  "reportEligible": False, "warnings": warnings, "sourceControls": capture.get("sourceControls", [])}
    result = {
        "analysisType": "realytics_cash_flow_engine_v1", "engineVersion": "cash_flow_engine-v2",
        "status": "completed", "dataStatus": "partial", "analysisOnly": True, "reportEligible": False,
        "sourceBasis": "captured_workbook_cash_flow", "summary": summary, "monthlyCashFlow": rows,
        "pfDrawSchedule": _pf_draw_schedule(rows), "salesCollectionSchedule": [row["cashIn"]["salesCollection"] for row in rows],
        "riskFlags": [{"code": "CAPTURED_WORKBOOK_REVIEW_REQUIRED", "severity": "warning", "message": "원본에 저장된 가정의 거래 재생입니다. 실제 약정과 사업수지·현금흐름 기준을 확인하세요."}],
        "scheduleProvenance": {"costSchedule": provenance, "salesCollection": provenance, "collectionAllocation": provenance,
                               "reportEligible": False},
        "reportFragments": {"reportEligible": False, "usageRestriction": "captured_workbook_analysis_only"},
        "sourceMetadata": {**request.get("sourceMetadata", {}), "analysisOnly": True, "reportEligible": False},
        "sourceControls": capture.get("sourceControls", []),
    }
    result["periodBasis"] = captured_period_basis(request, rows, monthly_financing=False)
    sale_selection = request.get("approvedSalePriceSelection") or {}
    if sale_selection.get("capturedWorkbookOverlay") is not None:
        _apply_captured_sale_overlay(result, capture["originalFileHash"], sale_selection)
    statutory_overlay = (request.get("statutoryCostSelection") or {}).get("capturedWorkbookOverlay")
    if statutory_overlay is not None:
        _apply_captured_statutory_overlay(result, capture["originalFileHash"], statutory_overlay)
    from use_cases.cashflow_workbook_edits import EDIT_KEY, apply_edit_overlay

    for review in request.get(EDIT_KEY, []):
        apply_edit_overlay(result, review)
    return result


def _adjust_captured_rollforward(result: dict, net_changes: list[int]) -> None:
    cumulative_change = 0
    rows = result["monthlyCashFlow"]
    for row, change in zip(rows, net_changes, strict=True):
        row["beginningCash"] += cumulative_change
        cumulative_change += change
        row["endingCash"] += cumulative_change
        row["netCashFlow"] += change
        row["netCashFlowBeforePfDraw"] += change
        row["netCashFlowBeforeAllFinancing"] += change
        row["cumulativeCashFlowBeforePfDraw"] += cumulative_change
        row["cumulativeCashFlowBeforeAllFinancing"] += cumulative_change
    peak = calculate_cashflow_max_minus_details([row["netCashFlowBeforeAllFinancing"] for row in rows])
    result["summary"].update(
        endingCash=rows[-1]["endingCash"], maxMinus=peak["max_minus"], maxMinusMonth=peak["max_minus_month"],
        peakUnfinancedOperatingRequirement=abs(peak["max_minus"]),
    )


def _apply_captured_sale_overlay(result: dict, source_hash: str, selection: dict) -> None:
    from core.captured_workbook_sales import private_housing_receipt_rows, reviewed_housing_receipts

    months = result["monthlyCashFlow"]
    overlay = selection["capturedWorkbookOverlay"]
    try:
        if overlay.get("sourceFileHash") != source_hash:
            raise ValueError("분양가 검토 원본과 보관 계산의 원본이 일치하지 않습니다.")
        originals = private_housing_receipt_rows(months)
        reviewed = reviewed_housing_receipts(selection["products"], len(months))
        baseline = sum(amount for _, amount in originals)
        total = sum(sum(month.values()) for month in reviewed)
        if (baseline != overlay.get("baselineHousingReceiptsKrw") or total != overlay.get("reviewedHousingReceiptsKrw")
                or total - baseline != selection.get("changeKrw")
                or result["summary"]["totalRevenue"] + total - baseline != selection.get("approvedScenarioTotalRevenueKrw")):
            raise ValueError("확인한 주택형별 수금이 원본 합계와 변경 후 금액에 일치하지 않습니다.")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise FinancialInputError(
            "보관 공동주택 수금의 대사 또는 원본을 확인하세요.",
            code="captured_workbook_sale_overlay_invalid",
        ) from exc

    changes = []
    for month, (key, old_amount), replacements in zip(months, originals, reviewed, strict=True):
        cash_in = month["cashIn"]
        if key is not None:
            del cash_in["salesCollection"][key]
        cash_in["salesCollection"].update(replacements)
        change = sum(replacements.values()) - old_amount
        cash_in["totalCashIn"] += change
        changes.append(change)
    summary = result["summary"]
    summary.update(
        sourceOperatingReceiptsBeforeSaleReviewKrw=summary["totalRevenue"],
        totalRevenue=summary["totalRevenue"] + total - baseline,
        status="source_plan_sale_price_overlay_review_required",
        revenueBasis="captured_operating_receipts_with_selected_housing_collection_changes",
    )
    _adjust_captured_rollforward(result, changes)
    result["scheduleProvenance"]["salesCollection"] = {
        **result["scheduleProvenance"]["salesCollection"],
        "salePriceMode": "recorded_reviewed_housing_collections",
        "financingTreatment": "original_workbook_flows_unchanged",
        "housingReceiptChangeKrw": total - baseline,
    }
    result["riskFlags"].append({
        "code": "CAPTURED_SALE_PRICE_OVERLAY",
        "severity": "warning",
        "message": "확인한 주택형별 수금을 적용했습니다. 대출 인출·이자·상환은 원본 계획 기준입니다.",
    })


def _apply_captured_statutory_overlay(result: dict, source_hash: str, overlay: dict) -> None:
    months = result["monthlyCashFlow"]

    def verify(condition: bool) -> None:
        if not condition:
            raise FinancialInputError("법정 비용 변경안이 원본 지출·기간과 일치하지 않습니다.",
                                      code="captured_workbook_statutory_overlay_invalid")

    verify(isinstance(overlay, dict) and overlay.get("sourceFileHash") == source_hash)
    changes = [0] * len(months)
    for removal in overlay["removals"]:
        month, key, amount = removal["monthIndex"], removal["transactionKey"], removal["amountKrw"]
        verify(type(month) is int and 0 <= month < len(months) and type(amount) is int and amount > 0)
        breakdown = months[month]["cashOut"]["sourceBreakdown"]
        verify(breakdown.get(key) == amount)
        del breakdown[key]
        changes[month] -= amount
    for insertion in overlay["insertions"]:
        month, amount = insertion["monthIndex"], insertion["otherCost"]
        verify(type(month) is int and 0 <= month < len(months) and type(amount) is int and amount > 0)
        breakdown = months[month]["cashOut"]["sourceBreakdown"]
        for label, value in insertion["sourceBreakdown"].items():
            key = "statutory_notice:" + label
            breakdown[key] = breakdown.get(key, 0) + value
        changes[month] += amount

    net_change = sum(changes)
    verify(overlay.get("netChangeKrw") == net_change)
    for row, change in zip(months, changes, strict=True):
        row["cashOut"]["otherCost"] += change
        row["cashOut"]["totalCashOut"] += change
    summary = result["summary"]
    summary.update(
        sourceOperatingCostBeforeNoticeKrw=summary["totalProjectCost"],
        sourceEndingCashBeforeNoticeKrw=summary["endingCash"],
        totalProjectCost=summary["totalProjectCost"] + net_change,
        status="source_plan_statutory_overlay_review_required",
        costBasis="captured_operating_payments_with_selected_statutory_notice_changes",
    )
    _adjust_captured_rollforward(result, [-change for change in changes])
    result["scheduleProvenance"]["costSchedule"] = {
        **result["scheduleProvenance"]["costSchedule"],
        "statutoryCostMode": "calendar_notice_overlay",
        "financingTreatment": "original_workbook_flows_unchanged",
        "statutoryCostNetChangeKrw": net_change,
    }
    result["riskFlags"].append({
        "code": "CAPTURED_STATUTORY_COST_OVERLAY",
        "severity": "warning",
        "message": "고지 일정을 반영한 분석입니다. 원본 금융 거래를 그대로 적용했으며 인출·이자·상환은 재산정하지 않았습니다.",
    })


def _project_month_count(request: Dict[str, Any]) -> int:
    schedule = schedule_month_indices(request.get("schedule"))
    if request.get("monthlyFinancing") is not None and not {"construction_start", "completion"} <= schedule.keys():
        raise FinancialInputError("월별 금융 검토 계산에는 착공·준공 일정이 모두 필요합니다. 기본 36개월을 대신 넣지 않습니다.",
                                  code="monthly_financing_schedule_required")
    candidates = [max(1, schedule["completion"])
                  if {"construction_start", "completion"} <= schedule.keys() else 36]
    candidates.extend(schedule.values())

    explicit_cost = request.get("costSchedule") or request.get("cost_schedule") or {}
    cost_rows = explicit_cost.get("rows") if isinstance(explicit_cost, dict) else explicit_cost
    for fallback_index, row in enumerate(cost_rows or []):
        if isinstance(row, dict):
            candidates.append(
                _non_negative_int(row.get("monthIndex", row.get("month_index", fallback_index)), fallback_index)
            )

    for product in request.get("productMix") or []:
        if not isinstance(product, dict):
            continue
        for step in product.get("collectionSteps") or []:
            if not isinstance(step, dict):
                continue
            monthly_amounts = step.get("monthlyCollectionAmounts")
            if isinstance(monthly_amounts, list) and monthly_amounts:
                candidates.append(len(monthly_amounts) - 1)
            candidates.append(_non_negative_int(step.get("dueMonth"), 0))

    for tranche in request.get("pfStructure") or []:
        if isinstance(tranche, dict):
            candidates.append(_non_negative_int(tranche.get("maturityMonths"), 0))
    horizon = max(candidates)
    if horizon > MAX_CASH_FLOW_HORIZON_MONTHS:
        raise ValueError(
            f"cash-flow horizon {horizon} exceeds the supported maximum "
            f"of {MAX_CASH_FLOW_HORIZON_MONTHS} months"
        )
    return horizon


def _non_negative_int(value: Any, default: int) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _sales_collection_schedule(request: Dict[str, Any], months: int) -> List[Dict[str, float]]:
    schedule = [{"contract": 0.0, "interim": 0.0, "balance": 0.0} for _ in range(months + 1)]
    for product in request.get("productMix", []):
        revenue = float(product.get("totalSalesRevenue") or 0.0)
        explicit_steps = product.get("collectionSteps") or []
        if explicit_steps:
            _apply_explicit_collection_steps(schedule, explicit_steps, months, revenue)
            continue
        collection = product.get("defaultCollection") or "manual"
        for item in _collection_template(collection, months):
            month = min(months, item["month"])
            label = item["label"]
            bucket = "balance" if "balance" in label else "contract" if "contract" in label else "interim"
            schedule[month][bucket] += revenue * item["rate"]
    return schedule


def _apply_explicit_collection_steps(
    schedule: List[Dict[str, float]],
    steps: List[Dict[str, Any]],
    months: int,
    revenue: float,
) -> None:
    """Apply workbook-derived collection rows before default asset schedules."""
    for step in steps:
        label = str(step.get("stage") or step.get("label") or "interim").lower()
        bucket = _collection_bucket(label)
        monthly_amounts = step.get("monthlyCollectionAmounts")
        if isinstance(monthly_amounts, list) and monthly_amounts:
            for month_index, amount in enumerate(monthly_amounts[: len(schedule)]):
                try:
                    schedule[month_index][bucket] += float(amount or 0.0)
                except (TypeError, ValueError):
                    continue
            continue
        due_month = step.get("dueMonth") or step.get("month")
        rate = step.get("collectionRate") or step.get("rate") or 0.0
        try:
            month = min(months, max(0, int(due_month or 0)))
            schedule[month][bucket] += revenue * float(rate)
        except (TypeError, ValueError):
            continue


def _collection_bucket(label: str) -> str:
    normalized_label = str(label).casefold()
    if any(token in normalized_label for token in ("balance", "\uC794\uAE08", "final")):
        return "balance"
    if any(token in normalized_label for token in ("contract", "\uACC4\uC57D", "deposit")):
        return "contract"
    if any(token in label for token in ("balance", "잔금", "final")):
        return "balance"
    if any(token in label for token in ("contract", "계약", "deposit")):
        return "contract"
    return "interim"


def _collection_template(collection: str, months: int) -> List[Dict[str, Any]]:
    if collection in {"10-60-30", "asset_component_schedule"}:
        return [
            {"label": "contract", "month": 0, "rate": 0.10},
            {"label": "interim_1", "month": 4, "rate": 0.10},
            {"label": "interim_2", "month": 8, "rate": 0.10},
            {"label": "interim_3", "month": 12, "rate": 0.10},
            {"label": "interim_4", "month": 16, "rate": 0.10},
            {"label": "interim_5", "month": 20, "rate": 0.10},
            {"label": "interim_6", "month": 24, "rate": 0.10},
            {"label": "balance", "month": months, "rate": 0.30},
        ]
    if collection == "10-50-40":
        return [
            {"label": "contract", "month": 0, "rate": 0.10},
            {"label": "interim_1", "month": 6, "rate": 0.10},
            {"label": "interim_2", "month": 12, "rate": 0.10},
            {"label": "interim_3", "month": 18, "rate": 0.10},
            {"label": "interim_4", "month": 24, "rate": 0.10},
            {"label": "interim_5", "month": 30, "rate": 0.10},
            {"label": "balance", "month": months, "rate": 0.40},
        ]
    if collection == "forward_sale_closing":
        return [{"label": "balance", "month": months, "rate": 1.0}]
    return [{"label": "balance", "month": months, "rate": 1.0}]


def cash_flow_cost_schedule_for_review(request: Dict[str, Any]) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
    """Return the same monthly cost basis used by the cash flow engine."""
    return _cost_schedule(request, _project_month_count(request))


def _cost_schedule(request: Dict[str, Any], months: int) -> Tuple[List[Dict[str, float]], Dict[str, Any]]:
    costs = request.get("sourcesAndUses", {}).get("cost", {})
    explicit = request.get("costSchedule") or request.get("cost_schedule") or {}
    explicit_rows = explicit.get("rows") if isinstance(explicit, dict) else explicit
    if isinstance(explicit_rows, list) and explicit_rows:
        mapped = _explicit_cost_schedule(explicit_rows, months)
        if any(sum(row.values()) for row in mapped):
            approval_status = str((explicit if isinstance(explicit, dict) else {}).get("approvalStatus") or "unapproved")
            locator = (explicit if isinstance(explicit, dict) else {}).get("sourceLocator") or _row_source_locator(explicit_rows)
            source_mode = "approved_schedule" if approval_status == "approved" else "evidence_schedule" if locator else "explicit_estimate"
            totals_warning = _cost_schedule_reconciliation_warning(mapped, costs)
            report_eligible = source_mode == "approved_schedule" and not totals_warning
            warnings = [totals_warning] if totals_warning else []
            if source_mode != "approved_schedule":
                warnings.append("monthly_cost_schedule_not_approved")
            return mapped, {
                "sourceMode": source_mode,
                "approvalStatus": approval_status,
                "sourceLocator": locator,
                "reportEligible": report_eligible,
                "warnings": warnings,
            }

    schedule = [
        {
            "landCost": 0.0,
            "constructionCost": 0.0,
            "financialCost": 0.0,
            "otherCost": 0.0,
        }
        for _ in range(months + 1)
    ]
    schedule[0]["landCost"] = float(costs.get("landCost") or 0.0)
    construction = float(costs.get("directConstructionCost") or 0.0)
    financial = float(costs.get("financialCost") or 0.0)
    other = float(costs.get("otherCost") or 0.0)
    construction_weights = _s_curve_weights(months)
    monthly_financial = financial / max(1, months)
    for month in range(1, months + 1):
        weight = construction_weights[month - 1]
        schedule[month]["constructionCost"] = construction * weight
        schedule[month]["financialCost"] = monthly_financial
        schedule[month]["otherCost"] = other * weight
    return schedule, {
        "sourceMode": "benchmark_estimate",
        "approvalStatus": "unapproved",
        "sourceLocator": None,
        "reportEligible": False,
        "warnings": [
            "monthly_cost_schedule_missing",
            "construction_and_other_costs_use_deterministic_s_curve_estimate",
            "financial_cost_uses_even_monthly_estimate",
        ],
    }


def _explicit_cost_schedule(rows: List[Dict[str, Any]], months: int) -> List[Dict[str, float]]:
    schedule = [
        {"landCost": 0.0, "constructionCost": 0.0, "financialCost": 0.0, "otherCost": 0.0}
        for _ in range(months + 1)
    ]
    for fallback_index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        try:
            month_index = int(row.get("monthIndex", row.get("month_index", fallback_index)))
        except (TypeError, ValueError):
            continue
        if month_index < 0 or month_index > months:
            continue
        for target, source_keys in COST_SCHEDULE_BUCKET_ALIASES.items():
            for source_key in source_keys:
                if source_key in row:
                    try:
                        schedule[month_index][target] += abs(float(row.get(source_key) or 0.0))
                    except (TypeError, ValueError):
                        pass
                    break
    return schedule


def _s_curve_weights(months: int) -> List[float]:
    if months <= 0:
        return []
    raw = []
    for month in range(1, months + 1):
        x = month / (months + 1)
        raw.append(max(0.0, x * (1.0 - x)))
    denominator = sum(raw) or 1.0
    return [value / denominator for value in raw]


def _row_source_locator(rows: List[Dict[str, Any]]) -> Dict[str, Any] | None:
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("sourceLocator"), dict) and row["sourceLocator"]:
            return row["sourceLocator"]
    return None


def _cost_schedule_reconciliation_warning(schedule: List[Dict[str, float]], costs: Dict[str, Any]) -> str | None:
    expected = {
        "landCost": float(costs.get("landCost") or 0.0),
        "constructionCost": float(costs.get("directConstructionCost") or 0.0),
        "financialCost": float(costs.get("financialCost") or 0.0),
        "otherCost": float(costs.get("otherCost") or 0.0),
    }
    actual = {key: sum(row.get(key, 0.0) for row in schedule) for key in expected}
    for key, expected_amount in expected.items():
        if expected_amount <= 0:
            continue
        if abs(actual[key] - expected_amount) > max(1.0, expected_amount * 0.001):
            return f"cost_schedule_total_mismatch:{key}"
    return None


def _pf_limit(request: Dict[str, Any]) -> float:
    return float(request.get("sourcesAndUses", {}).get("funding", {}).get("pfLoan") or 0.0)


def _tranche_limits(request: Dict[str, Any]) -> List[Dict[str, Any]]:
    tranches = []
    explicit_equity_only = bool(request.get("pfStructure"))
    for index, tranche in enumerate(request.get("pfStructure", []), start=1):
        if tranche.get("priority") == "equity" or tranche.get("name") == "equity":
            continue
        explicit_equity_only = False
        amount = float(tranche.get("amount") or 0.0)
        if amount <= 0:
            continue
        tranches.append({
            "tranche": tranche.get("tranche") or tranche.get("name") or f"Tranche {index}",
            "drawPriority": tranche.get("drawPriority") or tranche.get("repaymentPriority") or index,
            "remaining": amount,
        })
    if tranches:
        return sorted(tranches, key=lambda item: item["drawPriority"])
    if explicit_equity_only:
        return []
    pf_limit = _pf_limit(request)
    return [{"tranche": "PF Loan", "drawPriority": 1, "remaining": pf_limit}] if pf_limit else []


def _draw_by_priority(required_draw: float, tranche_limits: List[Dict[str, Any]]) -> Dict[str, float]:
    remaining_need = required_draw
    draw_by_tranche: Dict[str, float] = {}
    for tranche in tranche_limits:
        if remaining_need <= 0:
            break
        draw = min(remaining_need, tranche["remaining"])
        if draw > 0:
            tranche["remaining"] -= draw
            remaining_need -= draw
            draw_by_tranche[tranche["tranche"]] = draw
    return draw_by_tranche


def _collection_allocation_policy(request: Dict[str, Any]) -> Dict[str, Any]:
    raw = request.get("collectionAllocationRules") or request.get("collection_allocation_rules") or {}
    rules = raw.get("rules") if isinstance(raw, dict) else raw
    rules = [dict(item) for item in rules if isinstance(item, dict)] if isinstance(rules, list) else []
    approval_status = str((raw if isinstance(raw, dict) else {}).get("approvalStatus") or "unapproved")
    locator = (raw if isinstance(raw, dict) else {}).get("sourceLocator")
    if rules:
        source_mode = "approved_rule" if approval_status == "approved" else "evidence_rule" if locator else "explicit_estimate"
        return {
            "rules": rules,
            "sourceMode": source_mode,
            "approvalStatus": approval_status,
            "sourceLocator": locator,
            "reportEligible": source_mode == "approved_rule",
            "warnings": [] if source_mode == "approved_rule" else ["collection_allocation_rule_not_approved"],
        }
    return {
        "rules": [],
        "sourceMode": "benchmark_estimate",
        "approvalStatus": "unapproved",
        "sourceLocator": None,
        "reportEligible": False,
        "warnings": ["collection_allocation_rule_missing", "benchmark_75_25_rule_used_for_analysis_only"],
    }


def _sales_schedule_provenance(request: Dict[str, Any]) -> Dict[str, Any]:
    products = [row for row in request.get("productMix", []) if isinstance(row, dict)]
    explicit = [row for row in products if row.get("collectionSteps")]
    locators = [row.get("collectionSourceLocator") for row in explicit if isinstance(row.get("collectionSourceLocator"), dict)]
    approval_status = str((request.get("sourceMetadata") or {}).get("approvalStatus") or "unapproved")
    if explicit:
        source_mode = "approved_schedule" if approval_status == "approved" else "evidence_schedule" if locators else "explicit_estimate"
        return {
            "sourceMode": source_mode,
            "approvalStatus": approval_status,
            "sourceLocator": locators[0] if locators else None,
            "reportEligible": source_mode == "approved_schedule",
            "warnings": [] if source_mode == "approved_schedule" else ["sales_collection_schedule_not_approved"],
        }
    return {
        "sourceMode": "asset_template_estimate",
        "approvalStatus": "unapproved",
        "sourceLocator": None,
        "reportEligible": False,
        "warnings": ["sales_collection_schedule_missing", "asset_template_used_for_analysis_only"],
    }


def _allocate_sales_collection(
    sales_collection: Dict[str, float],
    month_index: int,
    completion_month: int,
    cumulative_sales_rate: float,
    policy: Dict[str, Any],
) -> Dict[str, float]:
    """Allocate sales proceeds into operating and repayment-reserve accounts.

    Baseline rule:
    - Before completion, contract/interim cash is split 75% operating / 25% repayment reserve.
    - Before completion, balance cash is swept 100% to repayment reserve.
    - At or after completion, all sales proceeds are swept to repayment reserve.
    """
    total = sum(sales_collection.values())
    rule = _matching_allocation_rule(policy.get("rules") or [], month_index, completion_month, cumulative_sales_rate)
    if rule:
        all_to_repayment = _rate(rule, "allSalesProceedsToRepayment", "all_sales_proceeds_to_repayment")
        if all_to_repayment is not None:
            repayment = total * all_to_repayment
            return {"operating": total - repayment, "repaymentReserve": repayment}
        contract_and_interim = float(sales_collection.get("contract") or 0.0) + float(sales_collection.get("interim") or 0.0)
        balance = float(sales_collection.get("balance") or 0.0)
        repayment_rate = _rate(rule, "contractAndInterimToRepayment", "contract_and_interim_to_repayment")
        operating_rate = _rate(rule, "contractAndInterimToOperating", "contract_and_interim_to_operating")
        if repayment_rate is None:
            repayment_rate = 1.0 - (operating_rate if operating_rate is not None else 0.0)
        balance_repayment_rate = _rate(rule, "balanceToRepayment", "balance_to_repayment")
        if balance_repayment_rate is None:
            balance_repayment_rate = 1.0
        repayment = contract_and_interim * repayment_rate + balance * balance_repayment_rate
        return {"operating": total - repayment, "repaymentReserve": repayment}

    if month_index >= completion_month:
        return {"operating": 0.0, "repaymentReserve": total}

    contract_and_interim = float(sales_collection.get("contract") or 0.0) + float(sales_collection.get("interim") or 0.0)
    balance = float(sales_collection.get("balance") or 0.0)
    operating = contract_and_interim * 0.75
    repayment = contract_and_interim * 0.25 + balance
    return {"operating": operating, "repaymentReserve": repayment}


def _matching_allocation_rule(
    rules: List[Dict[str, Any]],
    month_index: int,
    completion_month: int,
    cumulative_sales_rate: float,
) -> Dict[str, Any] | None:
    after_completion = month_index >= completion_month
    for rule in rules:
        phase = str(rule.get("phase") or rule.get("condition") or "").casefold()
        if "after_completion" in phase and not after_completion:
            continue
        if "before_completion" in phase and after_completion:
            continue
        minimum = _rate(rule, "minSalesRate", "min_sales_rate")
        maximum = _rate(rule, "maxSalesRate", "max_sales_rate")
        if minimum is not None and cumulative_sales_rate < minimum:
            continue
        if maximum is not None and cumulative_sales_rate > maximum:
            continue
        return rule
    return None


def _rate(payload: Dict[str, Any], *keys: str) -> float | None:
    for key in keys:
        if key not in payload:
            continue
        try:
            value = float(payload[key])
        except (TypeError, ValueError):
            return None
        return min(1.0, max(0.0, value))
    return None


def _total_revenue(request: Dict[str, Any]) -> float:
    return float(request.get("sourcesAndUses", {}).get("revenue", {}).get("totalSalesRevenue") or 0.0)


def _total_project_cost(request: Dict[str, Any]) -> float:
    return float(request.get("sourcesAndUses", {}).get("cost", {}).get("totalProjectCost") or 0.0)


def _risk_flags(
    max_minus: float,
    pf_limit: float,
    total_pf_draw: float,
    remaining_pf_limit: float,
    schedule_provenance: Dict[str, Any],
) -> List[Dict[str, Any]]:
    flags = []
    if abs(max_minus) > pf_limit:
        flags.append({
            "code": "MAX_MINUS_EXCEEDS_PF_LIMIT",
            "severity": "critical",
            "message": "Max Minus exceeds the available PF limit.",
        })
    if total_pf_draw > 0 and remaining_pf_limit <= 0:
        flags.append({
            "code": "PF_LIMIT_FULLY_DRAWN",
            "severity": "medium",
            "message": "PF limit is fully drawn during the cash-flow period.",
        })
    for component, provenance in schedule_provenance.items():
        if component == "reportEligible" or not isinstance(provenance, dict):
            continue
        if provenance.get("reportEligible"):
            continue
        flags.append({
            "code": f"CASH_FLOW_{component.upper()}_ESTIMATED",
            "severity": "high" if component == "costSchedule" else "medium",
            "message": f"{component} is not backed by an approved schedule and is not report-eligible.",
            "sourceLocator": provenance.get("sourceLocator"),
        })
    return flags


def _pf_draw_schedule(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            "monthIndex": row["monthIndex"],
            "period": row["period"],
            "pfDraw": row["cashIn"]["pfDraw"],
            "totalPfDraw": row["cashIn"]["totalPfDraw"],
            "remainingPfLimit": row["remainingPfLimit"],
        }
        for row in rows
        if row["cashIn"]["totalPfDraw"] > 0
    ]


def _report_fragments(
    summary: Dict[str, Any],
    risk_flags: List[Dict[str, Any]],
    schedule_provenance: Dict[str, Any],
) -> Dict[str, Any]:
    risk_text = "No critical cash-flow risk flag was generated." if not risk_flags else "; ".join(flag["code"] for flag in risk_flags)
    return {
        "reportEligible": bool(schedule_provenance.get("reportEligible")),
        "usageRestriction": None if schedule_provenance.get("reportEligible") else "review_required_not_for_approval_or_final_report",
        "cashFlowSummary": (
            f"{'Approved' if schedule_provenance.get('reportEligible') else 'Preliminary'} cash-flow analysis estimates Max Minus at {summary['maxMinus']:,.0f} KRW "
            f"and required PF limit at {summary['requiredPfLimit']:,.0f} KRW."
        ),
        "pfDrawSummary": (
            f"Total PF draw is estimated at {summary['totalPfDraw']:,.0f} KRW, "
            f"with undrawn limit of {summary['undrawnPfLimit']:,.0f} KRW."
        ),
        "riskOpinion": risk_text,
    }

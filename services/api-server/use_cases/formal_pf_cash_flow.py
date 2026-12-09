"""Keep a selected saved cash-flow run bound to an approved formal PF basis."""

from copy import deepcopy
from math import isclose

from use_cases.cash_flow import _approved_canonical_cash_flow_request
from use_cases.cash_flow_comparison import content_hash, run_issues, run_summary
from use_cases.cash_flow_dependencies import dependent_inputs

FORMAL_PF_CASH_FLOW_BASIS_KEY = "_formalPFCashFlowBasis"
FORMAL_PF_INTEGRATED_STATEMENT_KEY = "_formalPFIntegratedFeasibilityStatement"


def approved_cash_flow_basis(project: dict) -> dict | None:
    """Resolve the current canonical workbook without working-input fallbacks."""
    # An old or damaged canonical record remains ineligible. It can still be
    # inspected independently of the financial calculation selection.
    try:
        return _approved_canonical_cash_flow_request(project)
    except (TypeError, ValueError):
        return None


def _sales_reconcile(result: dict) -> bool:
    rows = result.get("salesCollectionSchedule")
    return bool(isinstance(rows, list) and rows and all(
        isinstance(row, dict) and set(row) == {"contract", "interim", "balance"}
        and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in row.values())
        for row in rows
    ) and isclose(
        sum(sum(row.values()) for row in rows), result["summary"]["totalRevenue"],
        rel_tol=1e-9, abs_tol=1e-6,
    ))


def cash_flow_choice(run: dict, approved_request: dict | None) -> dict:
    run_id = run.get("calculationRunId")
    issue = None
    if not run_id or run_issues(run):
        issue = "완료된 계산의 입력·결과를 검증할 수 없습니다."
    else:
        request, result = run["inputSnapshot"], run["resultSnapshot"]
        metadata = request.get("sourceMetadata") or {}
        fragments = result.get("reportFragments") or {}
        source = {key: value for key, value in request.items() if key != "financialInputHash"}
        if (any(isinstance(entry, dict) and
                (entry.get("analysisOnly") is True or entry.get("reportEligible") is False)
                for entry in (run, request, result, metadata, result.get("sourceMetadata")))
                or not isinstance(fragments, dict) or fragments.get("reportEligible") is not True
                or "capturedWorkbookCashFlow" in request):
            issue = "분석용·원본 재현 계산은 정식 PF 기준으로 선택할 수 없습니다."
        elif run_summary(run)["period"]["axis"] != "calendar":
            issue = "실제 달력 월차가 확인된 계산을 선택하세요."
        elif not isinstance(result.get("scheduleProvenance"), dict) or any(
            not isinstance(result["scheduleProvenance"].get(key), dict)
            or not result["scheduleProvenance"][key].get("sourceLocator")
            for key in ("costSchedule", "salesCollection", "collectionAllocation")
        ):
            issue = "지급·수금·분양대금 배분 일정의 원본 위치가 필요합니다."
        elif any(
            product.get("totalSalesRevenue") and (
                not product.get("collectionSteps") or not product.get("collectionSourceLocator")
            )
            for product in (request.get("productMix") or []) if isinstance(product, dict)
        ):
            issue = "모든 분양 상품의 수금 일정과 원본 위치를 확인하세요."
        elif not _sales_reconcile(result):
            issue = "저장된 월별 수금의 합계와 총매출이 일치하지 않습니다."
        elif not approved_request or source != approved_request:
            issue = "현재 승인된 사업수지와 같은 입력으로 다시 계산하세요."
        elif (run.get("inputDigest") or {}).get("capturePolicy") != "effective_request_v1":
            issue = "실행에 사용한 입력의 저장 기준을 확인할 수 없습니다."
    return {
        "calculationRunId": run_id,
        "createdAt": run.get("createdAt"),
        "eligible": issue is None,
        "issue": issue,
        "inputHash": content_hash(run["inputSnapshot"]) if issue is None else None,
        "resultHash": content_hash(run["resultSnapshot"]) if issue is None else None,
    }


def freeze_formal_cash_flow_basis(
    project: dict, run: dict, selection: dict, *, project_id: str, tenant_id: str | None,
) -> dict:
    if (str(run.get("projectId")) != str(project_id)
            or run.get("calculationRunId") != selection["calculationRunId"]
            or (tenant_id is not None and run.get("tenantId") != tenant_id)):
        raise LookupError("선택한 현금흐름 계산을 찾을 수 없습니다.")
    request = approved_cash_flow_basis(project)
    choice = cash_flow_choice(run, request)
    if choice["issue"]:
        raise ValueError(choice["issue"])
    if any(choice[key] != selection[key] for key in ("inputHash", "resultHash")):
        raise ValueError("선택한 계산의 검증값이 변경됐습니다. 목록을 새로고침하세요.")
    canonical = project["canonicalFeasibilityStudyV2"]["input_references"]
    return {
        "schemaVersion": "realytics-formal-pf-cash-flow-basis-v1",
        **selection,
        "effectiveInputHash": content_hash(request),
        "projectId": str(project_id),
        "tenantId": tenant_id,
        "sourceSnapshotId": canonical["approved_input_snapshot_id"],
        "sourceSnapshotHash": canonical["approved_input_snapshot_hash"],
        "effectiveReviewedInputs": {
            key: deepcopy(request[key]) for key in (
                "approvedSalePriceSelection", "marketSaleAssumption", "statutoryCostSelection",
            ) if key in request
        },
    }


def selected_cash_flow_finance_inputs(
    project: dict, request: dict, result: dict, basis: dict,
) -> tuple[dict, dict]:
    """Translate the exact cash-flow request to the existing PF agent inputs."""
    verify_selected_cash_flow_recalculation(basis, request, result)
    scenario, stress = dependent_inputs(request, result, basis["calculationRunId"])
    summary = result["summary"]
    return {
        "feasibility_input": {
            **(project.get("feasibility_input") or {}),
            "total_revenue": summary["totalRevenue"],
            "total_cost": summary["totalProjectCost"],
            "land_cost": stress["landCost"],
            "construction_cost": stress["constructionCost"],
            "finance_cost": stress["financeCost"],
            "other_cost": stress["otherCost"],
        },
        "product_mix": scenario["productMix"],
        "pf_structure": scenario["pfStructure"],
    }, stress


def verify_selected_cash_flow_recalculation(basis: dict, request: dict, result: dict) -> None:
    if (not isinstance(request, dict) or not isinstance(result, dict)
            or basis.get("effectiveInputHash") != content_hash(request)
            or basis.get("resultHash") != content_hash(result)):
        raise ValueError("저장 계산을 같은 입력과 엔진 결과로 재현하지 못했습니다. 기준 계산을 다시 저장하세요.")

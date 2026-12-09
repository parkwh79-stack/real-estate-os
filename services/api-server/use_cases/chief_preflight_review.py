"""Bounded, read-only business Agent reviews before requesting more documents."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite
from time import monotonic
from typing import Any, Callable

from agents.credit_review_agent import CreditReviewAgent
from agents.legal_review_agent import LegalReviewAgent
from agents.market_evidence_agent import MarketEvidenceAgent
from agents.market_product_depth_agent import MarketProductDepthAgent
from agents.pod_ai_reviewer_agent import PodAIReviewerAgent
from agents.risk_register_agent import RiskRegisterAgent
from core.calculations import tranche_rates
from integrations.market_data import MolitRtmsConnector, _http_get, lawd_cd_from_pnu, molit_display_connector
from schemas.orchestration import AgentHandoffEnvelope
from use_cases.cash_flow import (
    _registered_source_cash_flow_request,
    build_cash_flow_request_use_case,
    execute_cash_flow_request_use_case,
)
from use_cases.chief_deal_orchestration import _agent_pods, _missing_inputs, _workflow_track
from use_cases.chief_pod_preflight import POD_PURPOSES, _confirmed_parcels, run_chief_pod_preflight
from use_cases.chief_pod_records import stable_digest
from use_cases.chief_pod_work_orders import route_review_work_orders
from use_cases.chief_public_collection import collect_land_evidence
from use_cases.market_comparables import ASSET_TYPE_MAP, fetch_project_market_comparables, recent_deal_yms
from use_cases.land_legal_preview import with_mined_representative_address
from use_cases.parcel_pnu_resolution import canonical_project_parcel_rows, parcel_pnu
from use_cases.common import deep_merge
from use_cases.covenant_eod import evaluate_covenant_eod_use_case
from use_cases.developability_score import score_developability_use_case
from use_cases.development_feasibility import analyze_development_feasibility_use_case, development_feasibility_input_basis
from use_cases.legal_pod import run_legal_pod_use_case
from use_cases.marketability_review import analyze_marketability_use_case
from use_cases.pf_structure import build_pf_structure_input, execute_pf_structure_input
from use_cases.pod_execution_coordinator import PodExecutionCoordinator
from use_cases.statutory_cost_review import build_statutory_cost_review


RUNNER_VERSION = "realytics-chief-preflight-review-v7"

# These are consumed source inputs, not previous generated domain projections.
_INPUT_KEYS = {
    "land_legal": ("project", "land", "landLedger", "land_ledger", "land_acquisition", "landEvidence", "land_evidence",
                   "regulation", "regulatoryConstraintSnapshot", "legalContext", "covenants", "source_documents",
                   "sourceDocuments", "parsedFacts", "permit", "permits"),
    "market_product": ("project", "market", "marketEvidence", "market_evidence", "documentMarketEvidence",
                       "document_market_evidence", "documentParsedMarketFacts", "product_mix", "productMix",
                       "land", "landLedger", "regulation", "architectural_plan", "source_documents", "parsedFacts"),
    "cost_schedule": ("project", "land", "landLedger", "land_ledger", "land_acquisition", "regulation",
                      "architectural_plan", "feasibility_input", "costs",
                      "cost_assumptions", "sales_assumptions", "schedule", "project_schedule", "source_documents",
                      "feasibilityStudyV2", "canonicalFeasibilityStudyV2", "feasibilityStudyV2Draft", "logistics", "version"),
    "feasibility_cashflow": ("project", "land", "landLedger", "land_ledger", "land_acquisition", "regulation",
                             "architectural_plan", "feasibility_input",
                            "cost_assumptions", "sales_assumptions", "schedule", "project_schedule", "cashflow_input",
                            "sales_schedule", "salesCollectionSchedule", "product_mix", "productMix", "pf_structure",
                            "feasibilityStudyV2", "canonicalFeasibilityStudyV2", "logistics", "version", "_meta",
                            "activeAssumptionOverrides", "feasibilityStudyV2Draft", "expected_results"),
    "pf_credit": ("project", "land", "landEvidence", "regulation", "pf_structure", "feasibility_input",
                  "product_mix", "productMix", "schedule", "covenants", "legalContext", "source_documents",
                  "activeAssumptionOverrides", "adoptedRestructuringCures"),
    "public_policy": ("project", "land", "landLedger", "landEvidence", "regulation", "regulatoryConstraintSnapshot",
                      "legalContext", "publicContribution", "public_contribution", "policy", "source_documents"),
}
# Every parcel source participates in the same revision/consumption boundary.
for _pod in ("land_legal", "market_product", "public_policy", "cost_schedule", "feasibility_cashflow"):
    _INPUT_KEYS[_pod] += ("landLedgerSources",)
for _pod in ("cost_schedule", "pf_credit"):
    _INPUT_KEYS[_pod] += ("_meta",)
for _pod in ("cost_schedule", "feasibility_cashflow"):
    _INPUT_KEYS[_pod] += ("id",)
_INPUT_KEYS["feasibility_cashflow"] += ("source_documents", "pfStructure", "name", "projectName", "project_name")
_INPUT_KEYS["pf_credit"] += ("pfStructure",)
_BOOKKEEPING = {
    "createdAt", "updatedAt", "generatedAt", "timestamp", "reviewId", "legalReviewId", "permitReviewId",
    "handoffId", "artifactKey", "sourceArtifactKey", "runId", "agentRunId", "fetchedAt",
}


def _semantic_output(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _semantic_output(child) for key, child in value.items() if key not in _BOOKKEEPING}
    if isinstance(value, list):
        return [_semantic_output(child) for child in value]
    return value


def _source_projection(project_data: dict[str, Any]) -> dict[str, Any]:
    keys = set().union(*_INPUT_KEYS.values()) | {
        "feasibilityStudyV2Draft", "parsed_facts", "parsedFactCandidates",
        "approvedInputSnapshots", "activeApprovedInputSnapshot", "assumptions",
        "assumptionBook", "inputVersion", "regulatory_constraint_snapshot",
    }
    source = {key: deepcopy(project_data[key]) for key in keys if key in project_data and key != "_meta"}
    metadata = project_data.get("_meta")
    if isinstance(metadata, dict):
        relevant = {key: deepcopy(metadata[key]) for key in
                    ("parsing_source", "feasibilityFieldReviews", "feasibilityTermReviews",
                     "latestFeasibilityWorkbookCandidateId", "feasibilityWorkbookCandidates") if key in metadata}
        if relevant:
            source["_meta"] = relevant
    project = source.get("project")
    if isinstance(project, dict):
        for key in ("updatedAt", "createdAt", "stateVersion", "workflowTrack", "track"):
            project.pop(key, None)
    return source


def source_revision(project_data: dict[str, Any], workflow_track: str | None = None) -> str:
    track = _workflow_track(project_data, {"workflowTrack": workflow_track})
    return stable_digest({"source": _source_projection(project_data), "workflowTrack": track})


def _positive(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    try:
        number = float(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return False
    return 0 < number < float("inf")


def _reviewed_input_sources(source: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep exact archived-cell provenance for the working values actually consumed."""
    reviews = (source.get("_meta") or {}).get("feasibilityFieldReviews") or {}
    values = source.get("feasibility_input") or {}
    archives = {row.get("archiveId") for row in source.get("source_documents") or [] if isinstance(row, dict)}
    rows = []
    for field, review in reviews.items():
        if not isinstance(review, dict) or field not in values or review.get("value") != values[field]:
            continue
        document = review.get("sourceDocument") or {}
        if (review.get("origin") == "document_correction" and document.get("archiveId") in archives
                and document.get("archiveId") and review.get("sourceCell")):
            rows.append({"field": field, "value": values[field], "analysisOnly": True,
                         "sourceLocator": {"sourceType": "excel_cell", "archiveId": document["archiveId"],
                                           "cell": review["sourceCell"]}})
    return rows


def _preflight_cash_flow(project_id: str, source: dict[str, Any]) -> dict[str, Any]:
    """Keep regular cash flow and registered workbook replay on separate input bases."""
    values = source.get("feasibility_input") or {}
    canonical = source.get("canonicalFeasibilityStudyV2") or source.get("feasibilityStudyV2") or source.get("cashflow_input")
    has_working_basis = (
        _positive(values.get("total_revenue")) and _positive(values.get("total_cost"))
        and (source.get("schedule") or source.get("project_schedule"))
    )
    if canonical or has_working_basis:
        request = build_cash_flow_request_use_case(source)
        if "capturedWorkbookCashFlow" not in request:
            return {"cashFlowRunResult": execute_cash_flow_request_use_case(request)}
    return {"sourceCashFlowReview": _registered_cash_flow_review(project_id, source)}


def _registered_cash_flow_review(project_id: str, source: dict[str, Any]) -> dict[str, Any]:
    """Run the scoped Excel replay and carry its compact, analysis-only output."""
    if str(source.get("id") or (source.get("project") or {}).get("id")) != str(project_id):
        raise ValueError("Workbook review project binding is missing")
    request = _registered_source_cash_flow_request(source)
    if request is None:
        raise ValueError("Current cash-flow inputs are missing")
    result = execute_cash_flow_request_use_case(request)
    if result.get("sourceBasis") != "captured_workbook_cash_flow" or result.get("analysisOnly") is not True:
        raise ValueError("Expected an analysis-only source replay")

    raw = source["feasibilityStudyV2Draft"]["raw_import"]
    candidate = raw["candidateImport"]
    original_hash = raw["sourceDocument"]["originalFileHash"]
    # The request builder verifies the archive, draft digest and registered
    # project candidate. Display the matching source document.
    document = next(row for row in source["source_documents"] if isinstance(row, dict)
                    and row.get("originalFileHash") == original_hash
                    and row.get("feasibilityStudyV2DraftHash") == candidate["draftHash"]
                    and row.get("documentType") == "feasibility_workbook")
    summary = result["summary"]
    rows = result["monthlyCashFlow"]
    period = result.get("periodBasis") or {}
    kind = period.get("kind")
    start = period.get("calendarStart") or (rows[0].get("period") if rows else None)
    peak_ordinal = summary.get("maxMinusMonth")
    # The engine reports a one-based row ordinal, even for source-sequence periods.
    peak = rows[peak_ordinal - 1] if isinstance(peak_ordinal, int) and 0 < peak_ordinal <= len(rows) else {}
    declared_totals = {
        key: value
        for key, value in (summary.get("businessDeclaredTotals") or {}).items()
        if isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)
    }
    return {
        "status": "replayed",
        "sourceBasis": "captured_workbook_cash_flow",
        "analysisOnly": True,
        "reportEligible": False,
        "sourceDocument": {
            "archiveId": document.get("archiveId"),
            "originalFileName": document.get("originalFileName") or raw.get("sourceWorkbook"),
            "originalFileHash": original_hash,
        },
        "periodKind": kind,
        "calendarStart": start if kind == "calendar_monthly" else None,
        "periodCount": len(rows),
        "businessDeclaredTotals": declared_totals,
        "operatingReceiptsKrw": summary["totalRevenue"],
        "operatingPaymentsKrw": summary["totalProjectCost"],
        "peakUnfinancedOperatingRequirementKrw": summary["peakUnfinancedOperatingRequirement"],
        "peakPeriod": peak.get("period"),
        "peakSourceLocator": peak.get("sourceLocator"),
        "plannedFinancing": {
            "pfLimitKrw": summary.get("pfLimit"),
            "scheduledPfDrawKrw": summary["totalPfDraw"],
            "scheduledPrincipalRepaymentKrw": summary["totalPrincipalRepaid"],
            "scheduledEquityContributionKrw": summary["totalEquityContribution"],
        },
        "sourceControlMismatchCount": sum(row.get("passed") is not True for row in result.get("sourceControls") or []),
        "requestHash": stable_digest(request),
        "resultHash": stable_digest(result),
    }


def _source_funding_comparison(workbook_review: dict[str, Any]) -> dict[str, Any]:
    """Compare a captured funding plan with its own cash shortfall before financing."""
    planned = workbook_review["plannedFinancing"]
    pf_limit = planned.get("pfLimitKrw")
    peak = workbook_review["peakUnfinancedOperatingRequirementKrw"]
    return {
        "status": "review_required",
        "comparisonBasis": "captured_workbook_plan_limit_vs_peak_before_all_financing",
        "analysisOnly": True,
        "reportEligible": False,
        "sourceResultHash": workbook_review["resultHash"],
        "peakPeriod": workbook_review.get("peakPeriod"),
        "peakUnfinancedOperatingRequirementKrw": peak,
        "workbookPlannedPfLimitKrw": pf_limit if _positive(pf_limit) else None,
        "peakLessWorkbookPlannedPfLimitKrw": peak - pf_limit if _positive(pf_limit) else None,
        "scheduledPfDrawKrw": planned["scheduledPfDrawKrw"],
        "scheduledPrincipalRepaymentKrw": planned["scheduledPrincipalRepaymentKrw"],
        "scheduledEquityContributionKrw": planned["scheduledEquityContributionKrw"],
        "unconfirmedItems": ["실제 대출 한도·금리·수수료·만기·상환순위", "자기자본 납입과 PF 인출 시점·선행조건"],
    }


def _market_price_benchmark_review(depth: dict[str, Any]) -> dict[str, Any] | None:
    """Carry the reviewed benchmark's per-area price and archived evidence, never sales totals."""
    benchmark = depth.get("priceBenchmark") or {}
    if benchmark.get("status") != "available":
        return None
    subjects = []
    eligible = (item for item in benchmark.get("subjects") or [] if item.get("status") == "available")
    for subject in eligible:
        reference_prices = []
        for kind in ("presaleOffers", "presales", "transactions"):
            group = subject.get(kind) or {}
            if group.get("medianPerPy") is None:
                continue
            locators = []
            for case in group.get("cases") or []:
                locator = case.get("sourceLocator") or {}
                if not locator.get("archiveId") or not (
                    locator.get("pageNumber") or (locator.get("sheetName") and locator.get("cellReference"))
                ):
                    continue
                located = {field: locator[field] for field in ("archiveId", "pageNumber", "sheetName", "cellReference")
                           if locator.get(field) is not None}
                if type(locator.get("row")) is int:
                    located["row"] = locator["row"]
                if located not in locators:
                    locators.append(located)
                if len(locators) == 3:
                    break
            if locators:
                reference_prices.append({
                    "kind": kind, "count": group["count"], "medianPerPy": group["medianPerPy"],
                    "sourceLocators": locators,
                })
        if reference_prices:
            subjects.append({
                **{field: subject[field] for field in ("productType", "productName", "areaBasis", "areaSqm", "baseDate")},
                "referencePrices": reference_prices,
            })
        if len(subjects) == 6:
            break
    if not subjects:
        return None
    return {
        "schemaVersion": "realytics-preflight-market-price-benchmark-v1",
        "sourceAgent": "MarketProductDepthAgent",
        "status": "available",
        "analysisOnly": True,
        "reportEligible": False,
        "asOfDate": benchmark["asOfDate"],
        "subjects": subjects,
    }


def _has_valid_pf_rate(tranche: dict[str, Any]) -> bool:
    interest, _ = tranche_rates(tranche)
    if isinstance(interest, bool):
        return False
    try:
        value = float(str(interest).replace(",", ""))
    except (ValueError, TypeError):
        return False
    return isfinite(value) and value >= 0


def _execute_agents(
    project_id: str, pod_key: str, source: dict[str, Any], *, allow_public_lookups: bool,
) -> dict[str, Any]:
    """Only direct existing domain calls run here, with no durable runtime."""
    result: dict[str, Any] = {}
    patch: dict[str, Any] = {}
    executions: list[dict[str, Any]] = []

    def call(agent: str, key: str, execute: Callable[[], Any]) -> Any:
        try:
            output = execute()
        except ValueError:
            executions.append({"agentId": agent, "status": "needs_material", "reason": "input_incomplete"})
            return None
        except Exception:
            executions.append({"agentId": agent, "status": "failed", "reason": "agent_error"})
            return None
        result[key] = output
        executions.append({"agentId": agent, "status": "completed"})
        return output

    if pod_key == "land_legal":
        if allow_public_lookups:
            legal_options = {"autoEnrichLand": False, "statutoryCostResearch": True}
            legal_options.update(source.get("_chiefPermitOptions") or {})
            legal = call("LegalReviewAgent", "legalPod", lambda: run_legal_pod_use_case(
                project_id, deepcopy(source), legal_options, persist=False,
            ))
            if isinstance(legal, dict):
                result["legalPermitReview"] = legal.get("legalReview")
                patch = {key: value for key, value in {
                    "legalPermitReview": legal.get("legalReview"), "buildableEnvelope": legal.get("buildableEnvelope"),
                }.items() if isinstance(value, dict)}
        else:
            legal = call("LegalReviewAgent", "legalPermitReview", lambda: LegalReviewAgent().review(source))
            if isinstance(legal, dict):
                patch["legalPermitReview"] = legal
        result["supportScope"] = "preliminary_land_rights_and_permit_review"
    elif pod_key == "market_product":
        evidence = call("MarketEvidenceAgent", "marketEvidenceReview", lambda: MarketEvidenceAgent().review(source))
        current = deepcopy(source)
        if isinstance(evidence, dict):
            # Archived working inputs may be inspected, but cannot overwrite a saved
            # user value or promote a Parser candidate into an approved input.
            proposed = evidence.get("marketPayloadPatch") or {}
            current = deep_merge(proposed, current)
            current["marketEvidenceReview"] = evidence
            patch["marketEvidenceReview"] = evidence
        market = call("MarketabilityAgent", "marketabilityAnalysis", lambda: analyze_marketability_use_case(current))
        if isinstance(market, dict):
            patch["marketabilityAnalysis"] = market
            depth = call("MarketProductDepthAgent", "marketProductDepth", lambda: MarketProductDepthAgent().analyze(
                current, market, options={"podAiReviewMode": "deterministic"},
                reviewed_market_evidence=source.get("_chiefReviewedMarketEvidence") or (),
            ))
            benchmark_review = _market_price_benchmark_review(depth) if isinstance(depth, dict) else None
            if benchmark_review:
                patch["marketPriceBenchmarkReview"] = benchmark_review
    elif pod_key in {"cost_schedule", "feasibility_cashflow"}:
        basis = development_feasibility_input_basis(source)
        feasibility = call("DevelopmentFeasibilityAgent", "developerFeasibility",
                           lambda: analyze_development_feasibility_use_case(basis))
        # Legacy zero-filled summaries stay labelled as incomplete analysis.
        # Never copy their revenue/cost values into the user's input.
        if isinstance(feasibility, dict):
            if pod_key == "cost_schedule":
                result["costBreakdown"] = feasibility.get("costs") or {}
                result["dataQualityMissingFields"] = (feasibility.get("dataQuality") or {}).get("missingFields") or []
                patch["costSchedule"] = {"costBreakdown": result["costBreakdown"],
                                         "dataQualityMissingFields": result["dataQualityMissingFields"]}
            else:
                patch["developerFeasibility"] = feasibility
        review = build_statutory_cost_review(
            source,
            legal_review=source.get("legalPermitReview"),
            market_review=source.get("marketEvidenceReview"),
            cost_review=result if pod_key == "cost_schedule" else source.get("costSchedule"),
        )
        result["statutoryCostReview"] = review
        if pod_key == "feasibility_cashflow":
            if source.get("marketPriceBenchmarkReview"):
                result["marketPriceBenchmarkReview"] = deepcopy(source["marketPriceBenchmarkReview"])
            cash = call("CashFlowEngineAgent", "cashFlowExecution", lambda: _preflight_cash_flow(project_id, source))
            if isinstance(cash, dict):
                result.pop("cashFlowExecution")
                result.update(cash)
                patch.update(cash)
    elif pod_key == "pf_credit":
        def pf_calculation():
            request = build_pf_structure_input(source)
            rows = request.get("tranches")
            if not isinstance(rows, list) or not rows or not all(
                isinstance(row, dict) and _positive(row.get("amount")) and _has_valid_pf_rate(row)
                for row in rows
            ):
                raise ValueError("Loan amount and rate need review")
            if not _positive(request.get("total_revenue")) or not _positive(request.get("total_cost")):
                raise ValueError("Current revenue and cost need review")
            return execute_pf_structure_input(request)
        pf = call("PFStructuringAgent", "pfStructure", pf_calculation)
        if isinstance(pf, dict):
            patch["pfStructureAnalysis"] = pf
        artifacts = {key: source[key] for key in
                     ("legalPermitReview", "marketabilityAnalysis", "developerFeasibility", "cashFlowRunResult")
                     if key in source}
        if isinstance(pf, dict):
            artifacts["pfStructure"] = pf
        workbook_review = source.get("sourceCashFlowReview")
        if isinstance(workbook_review, dict) and workbook_review.get("analysisOnly") is True:
            result["sourceCashFlowReview"] = workbook_review
            funding = _source_funding_comparison(workbook_review)
            result["sourceCashFlowFundingReview"] = funding
            artifacts.pop("developerFeasibility", None)
            artifacts.pop("cashFlowRunResult", None)
            # The replay supports timing and funding review, so keep current
            # sales/cost/loan assumptions pending instead of copying values.
            check = {
                "key": "workbook_cash_flow_basis_review",
                "label": "사업수지 원본 현금흐름 대사",
                "status": "blocking",
                "message": "원본 계획의 자금 흐름을 확인했습니다. PF 평가에는 매출·비용과 대출 약정 조건 확인이 필요합니다.",
                "sourceArtifact": "sourceCashFlowReview",
            }
            checks = [check]
            difference = funding.get("peakLessWorkbookPlannedPfLimitKrw")
            if difference is not None and difference > 0:
                checks.append({
                    "key": "workbook_planned_pf_below_unfinanced_peak",
                    "label": "원본 계획 PF 한도와 최대 자금 부족액 비교",
                    "status": "warning",
                    "message": "원본 계획의 PF 한도가 금융 반영 전 최대 자금 부족액보다 작습니다. 자기자본 납입과 인출 일정을 대조해 주세요.",
                    "leftSource": "sourceCashFlowFundingReview.peakUnfinancedOperatingRequirementKrw",
                    "leftValue": funding["peakUnfinancedOperatingRequirementKrw"],
                    "rightSource": "sourceCashFlowFundingReview.workbookPlannedPfLimitKrw",
                    "rightValue": funding["workbookPlannedPfLimitKrw"],
                })
            artifacts["dataQualityReview"] = {"checks": checks}
            artifacts["reconciliationGate"] = {"status": "blocking", "checks": checks}
        risk = call("RiskRegisterAgent", "riskRegister", lambda: RiskRegisterAgent().build(source, artifacts))
        if isinstance(risk, dict):
            artifacts["riskRegister"] = risk
            patch["riskRegister"] = risk
        credit = call("CreditReviewAgent", "creditReviewDecision", lambda: CreditReviewAgent().decide(source, artifacts))
        if isinstance(credit, dict):
            patch["creditReviewDecision"] = credit
        call("CovenantEodAgent", "covenantEod", lambda: evaluate_covenant_eod_use_case(source))
    else:
        score = call("DevelopabilityScoreAgent", "developabilityScore", lambda: score_developability_use_case(source))
        if isinstance(score, dict):
            patch["publicPolicyReview"] = {"developabilityScore": score, "analysisOnly": True}
        result["supportScope"] = "existing_developability_review"
        result["policyScenarioReview"] = {"status": "available_on_request", "workspacePath": "developer-business-plan",
                                          "section": "public-policy-scenarios"}
        result["unsupportedTasks"] = ["automatic_statutory_valuation", "legal_approval_optimization"]

    input_sources = _reviewed_input_sources(source)
    if input_sources:
        result["inputSources"] = input_sources
    review = call("PodAIReviewerAgent", "review", lambda: PodAIReviewerAgent().review_pod(
        project_id=project_id, pod_key=pod_key, source_artifact=result, project_data=source,
        source_artifact_key="preflight:" + stable_digest([project_id, pod_key, source]),
        options={"podAiReviewMode": "deterministic"},
    ))
    findings = review.get("deterministicFindings", []) if isinstance(review, dict) else []
    for execution in executions:
        output = result.get({"DevelopmentFeasibilityAgent": "developerFeasibility",
                             "MarketabilityAgent": "marketabilityAnalysis"}.get(execution["agentId"], ""))
        if isinstance(output, dict) and (
            (output.get("dataQuality") or {}).get("missingFields") or output.get("missingRequiredData")
        ):
            execution["status"] = "needs_material"
            execution["reason"] = "source_values_incomplete"
    result["analysisOnly"] = True
    result["reportEligible"] = False
    status = "failed" if any(row["status"] == "failed" for row in executions) else (
        "needs_material" if any(row["status"] == "needs_material" for row in executions) else "completed"
    )
    return {"result": result, "patch": patch, "agentExecutions": executions, "status": status,
            "findings": findings, "workOrders": []}


def _ancestors(pod_key: str, dependencies: dict[str, list[str]]) -> list[str]:
    result: list[str] = []
    def visit(key: str) -> None:
        for parent in dependencies[key]:
            if parent not in result:
                visit(parent)
                result.append(parent)
    visit(pod_key)
    return result


def _view_for_pod(
    pod_key: str, source: dict[str, Any], dependencies: dict[str, list[str]], state: dict[str, Any],
) -> dict[str, Any]:
    keys = (*_INPUT_KEYS[pod_key], *_SCOPED_EVIDENCE_KEYS.get(pod_key, ()))
    view = {key: deepcopy(source[key]) for key in keys if key in source}
    for parent in _ancestors(pod_key, dependencies):
        if (state.get(parent) or {}).get("patch"):
            view.update(deepcopy(state[parent]["patch"]))
    return view


_SCOPED_EVIDENCE_KEYS = {
    "land_legal": ("_chiefPermitOptions",),
    "market_product": ("_chiefReviewedMarketEvidence", "marketEvidenceStatus"),
}


def _input_hash(pod_key: str, source: dict[str, Any], dependencies: list[str], state: dict[str, Any], allow_public: bool) -> str:
    keys = (*_INPUT_KEYS[pod_key], *_SCOPED_EVIDENCE_KEYS.get(pod_key, ()))
    return stable_digest({
        "runnerVersion": RUNNER_VERSION, "source": {key: source[key] for key in keys if key in source},
        "upstream": {key: (state.get(key) or {}).get("outputHash") for key in dependencies},
        "publicLookups": allow_public if pod_key == "land_legal" else None,
    })


_MIXED_OR_UNKNOWN_MARKET_TYPES = {"", "unknown", "other", "mixed_use", "주상복합", "development", "부동산 개발"}
_UNSUITABLE_MARKET_PROXIES = {"serviced_residence", "생활숙박시설", "생숙", "knowledge_industry_center", "지식산업센터"}
_MAX_MARKET_REQUESTS = 4
_MAX_MARKET_RECORDS = 12


def _market_asset_type(value: Any) -> str | None:
    name = str(value or "").strip().lower()
    if name in _MIXED_OR_UNKNOWN_MARKET_TYPES or name in _UNSUITABLE_MARKET_PROXIES:
        return None
    return ASSET_TYPE_MAP.get(name)


def _market_asset_basis(source: dict[str, Any]) -> tuple[tuple[str, ...], str | None]:
    """Resolve only exact types from the stored project or a bound workbook."""
    from use_cases.approved_workbook_authority import has_authoritative_workbook_snapshot_binding
    from use_cases.workbook_import_approval import is_registered_workbook_candidate

    project_type = str((source.get("project") or {}).get("type") or "").strip().lower()
    stored_type = _market_asset_type(project_type)
    if stored_type is None and project_type not in _MIXED_OR_UNKNOWN_MARKET_TYPES:
        return (), None

    study = source.get("canonicalFeasibilityStudyV2")
    basis = "approved_workbook"
    project_id = source.get("id") or (source.get("project") or {}).get("id")
    if (not isinstance(study, dict) or not project_id or str(study.get("project_id")) != str(project_id)
            or not has_authoritative_workbook_snapshot_binding(study)):
        study = source.get("feasibilityStudyV2Draft")
        basis = "registered_workbook"
        document = (study.get("raw_import") or {}).get("sourceDocument") if isinstance(study, dict) else None
        if not isinstance(document, dict) or not is_registered_workbook_candidate(source, document):
            study = None

    if isinstance(study, dict):
        declared = _market_asset_type(study.get("asset_type"))
        asset_types = {asset for row in study.get("product_mix") or [] if isinstance(row, dict)
                       and (asset := _market_asset_type(row.get("asset_type")))}
        if declared:
            asset_types.add(declared)
        if stored_type and asset_types and stored_type not in asset_types:
            return (), None
        if asset_types and (not stored_type or asset_types != {stored_type}):
            return tuple(sorted(asset_types)), basis
    return ((stored_type,), "stored_project_type") if stored_type else ((), None)


def _collect_market_segments(
    working: dict[str, Any], lawd_cd: str, assets: tuple[str, ...], basis: str, previous: dict[str, Any], *,
    deadline: float, retry_failed: bool, lookup: dict[str, Any],
) -> None:
    """Keep district preview samples separated by product; never form a pooled price."""
    market = working.get("market") or {}
    preview_only = basis != "stored_project_type"
    lookup.update(comparisonBasis=basis, comparisonScope="district", previewOnly=preview_only)
    if monotonic() >= deadline:
        lookup.update(status="deferred", message="다음 이어가기에서 공개 조회를 확인합니다.")
        return

    def get_with_deadline(url: str) -> str:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Public market preview budget exhausted")
        return _http_get(url, timeout=min(2.0, remaining))

    connector = MolitRtmsConnector(http_get=get_with_deadline)
    if preview_only or not connector.configured():
        display_connector = molit_display_connector(http_get=get_with_deadline)
        if display_connector.configured():
            connector = display_connector
            preview_only = True
            lookup["previewOnly"] = True
    if not connector.configured():
        lookup.update(status="unavailable", message="실거래 조회 연결 설정을 확인해 주세요.")
        return

    old_segments = {
        segment["assetType"]: segment for check in previous.get("lookups") or []
        if check.get("key") == "market" and check.get("comparisonBasis") == basis
        for segment in check.get("segmentResults") or [] if segment.get("assetType") in assets
    }
    old_preview = market.get("publicComparisonPreview") or {}
    by_type = deepcopy(old_preview.get("recordsByAssetType") or {}) if old_preview.get("lawdCd") == lawd_cd else {}
    months = recent_deal_yms(min(3, _MAX_MARKET_REQUESTS // len(assets)))
    rows_per_asset = _MAX_MARKET_RECORDS // len(assets)
    segments = []
    for asset in assets:
        prior = old_segments.get(asset) or {}
        if prior.get("status") in {"checked", "empty"} or (prior.get("status") == "failed" and not retry_failed):
            segments.append(deepcopy(prior))
            continue
        if monotonic() >= deadline:
            segments.append({"assetType": asset, "status": "deferred", "resultCount": 0})
            continue
        try:
            rows, diagnostic = fetch_project_market_comparables(
                working, connector=connector, deal_yms=months, lawd_cd=lawd_cd,
                asset_type=asset, per_month_rows=30, max_records=rows_per_asset,
            )
        except Exception:
            rows, diagnostic = [], {"status": "failed"}
        returned = bool(rows)
        if preview_only:
            rows = [row for row in rows if row.get("source") == "molit_rtms" and row.get("dealKind") == "trade"
                    and row.get("productType") == asset and row.get("lawdCd") == lawd_cd
                    and row.get("sourceUrlOrEvidenceId")]
        month_checks = diagnostic.get("perMonth") or []
        empty = not returned and diagnostic.get("status") == "empty" and (
            not month_checks or all(row.get("status") == "empty" for row in month_checks)
        )
        status = "checked" if rows else "empty" if empty else "deferred" if monotonic() >= deadline else "failed"
        segments.append({"assetType": asset, "status": status, "resultCount": len(rows)})
        if rows:
            if preview_only:
                by_type[asset] = rows
            else:
                working["market"] = {**market, "transactionComparables": rows}

    if by_type:
        working["market"] = {**market, "publicComparisonPreview": {
            "lawdCd": lawd_cd, "scope": "district", "comparisonBasis": basis,
            "analysisOnly": True, "reportEligible": False, "recordsByAssetType": by_type,
        }}
    status = next(value for value in ("deferred", "failed", "checked", "empty")
                  if any(row["status"] == value for row in segments))
    messages = {
        "checked": "시군구 실거래를 상품 유형별로 조회했습니다. 사업장 비교사례는 별도로 선정해 주세요."
        if preview_only else "해당 지역·유형의 거래를 이번 검토에서 확인했습니다.",
        "deferred": "남은 상품 유형의 실거래 조회를 이어서 확인합니다.",
        "failed": "일부 상품 유형의 실거래 조회가 실패했습니다. 조회된 자료는 유형별로 확인할 수 있습니다.",
        "empty": "조회한 시군구·상품 유형의 거래를 확인하지 못했습니다.",
    }
    lookup.update(status=status, message=messages[status], segmentResults=segments,
                  checkedCount=sum(row["status"] == "checked" for row in segments), requestedCount=len(assets))


def _collect_public(
    project_id: str, source: dict[str, Any], previous: dict[str, Any] | None, *,
    retry_failed: bool, deadline: float, candidate_source: dict[str, Any] | None = None,
) -> dict[str, Any]:
    candidate_source = source if candidate_source is None else candidate_source
    market_assets, market_basis = _market_asset_basis(source)
    identity = stable_digest({
        "lookupContract": "parcel_address_and_market_types_v3",
        "parcels": canonical_project_parcel_rows(candidate_source), "land": candidate_source.get("land"),
        "marketAssets": market_assets, "marketBasis": market_basis,
        "market": source.get("market"), "landEvidence": source.get("landEvidence"),
    })
    old = previous if isinstance(previous, dict) and previous.get("inputHash") == identity else {}
    attempted = int(old.get("attempts") or 0)
    failed = any(row["status"] == "failed" for row in old.get("lookups") or [])
    deferred = any(row["status"] == "deferred" for row in old.get("lookups") or [])
    if old and (attempted >= 18 or (not deferred and (not failed or not retry_failed or int(old.get("failureAttempts") or 0) >= 3))):
        return deepcopy(old)
    working = deep_merge(candidate_source, old.get("patch") or {})
    cadastral_matches = []
    checked, lookup = _confirmed_parcels(
        project_id, working, allow_live=True, cadastral_matches=cadastral_matches,
        reviewed_pnus=frozenset(old.get("reviewedPnus") or []),
    )
    lookup["podKey"] = "land_legal"
    lookups = [lookup]
    evidence = deepcopy(working.get("landEvidence") or {})
    rows = list(evidence.get("records") or [])
    for record in cadastral_matches:
        if record not in rows:
            rows.append(record)
    if rows:
        evidence["records"] = rows
        working["landEvidence"] = evidence
    land_lookups, land_tasks = collect_land_evidence(
        working, checked, old.get("landTasks") or {}, deadline=deadline, retry_failed=retry_failed,
    )
    lookups.extend(land_lookups)
    market = working.get("market") or {}
    market_lookup = {"key": "market", "label": "국토교통부 실거래가", "podKey": "market_product"}
    parcels = canonical_project_parcel_rows(working)
    if not parcels and parcel_pnu(working.get("land") or {}):
        parcels = [working["land"]]
    if checked and any(parcel_pnu(row) not in checked for row in parcels) and lookup["status"] == "checked":
        lookup["status"] = "deferred"
        lookup["message"] = "검증된 필지를 유지하며 다음 대상 필지를 이어서 확인합니다."
    districts = {lawd_cd_from_pnu(pnu) for pnu in checked}
    if market.get("transactionComparables") or market.get("manualComparables"):
        market_lookup.update(status="available", message="저장된 비교자료를 사용했습니다.")
    elif not parcels or any(parcel_pnu(row) not in checked for row in parcels) or len(districts) != 1 or None in districts:
        market_lookup.update(status="needs_input", message="대상 필지와 시군구 확인이 필요합니다.")
    elif not market_assets or not market_basis or len(market_assets) > _MAX_MARKET_REQUESTS:
        market_lookup.update(status="needs_input", message="비교할 자산 유형의 확인이 필요합니다.")
    else:
        _collect_market_segments(working, next(iter(districts)), market_assets, market_basis, old,
                                 deadline=deadline, retry_failed=retry_failed, lookup=market_lookup)
    lookups.append(market_lookup)
    patch = {key: deepcopy(working[key]) for key in
             ("land", "landLedger", "land_ledger", "landLedgerSources", "land_acquisition", "landEvidence", "market")
             if key in working and working.get(key) != source.get(key)}
    failed_now = any(row["status"] == "failed" for row in lookups)
    return {"inputHash": identity, "patch": patch, "lookups": lookups, "attempts": attempted + 1,
            "landTasks": land_tasks, "reviewedPnus": sorted(checked),
            "failureAttempts": int(old.get("failureAttempts") or 0) + 1 if failed_now else 0}


def _draft_review_links(
    source: dict[str, Any], requests: list[dict[str, Any]], source_replay: dict[str, Any] | None = None,
) -> None:
    """Link the workbook and exact checked cells to the remaining input review."""
    draft = source.get("feasibilityStudyV2Draft")
    if not isinstance(draft, dict):
        return
    raw = draft.get("raw_import")
    raw = raw if isinstance(raw, dict) else {}
    origin = raw.get("sourceDocument") or draft.get("sourceDocument") or {}
    if not isinstance(origin, dict):
        return
    archive = str(origin.get("archiveId") or origin.get("originalFileHash") or origin.get("sha256") or "")
    documents = source.get("source_documents") or source.get("sourceDocuments") or []
    matching = next((row for row in documents if isinstance(row, dict) and archive and archive in {
        str(row.get("archiveId") or ""), str(row.get("originalFileHash") or ""), str(row.get("sha256") or ""),
    }), None)
    if not matching:
        return
    mapping = raw.get("financialMapping")
    replay_archive = ((source_replay or {}).get("sourceDocument") or {}).get("archiveId")
    checked_fields = mapping.get("sourceFields") if replay_archive == archive and isinstance(mapping, dict) else None
    checked_fields = checked_fields if isinstance(checked_fields, dict) else {}
    required_cells = {
        "revenue_assumption_missing": ("total_revenue",),
        "cost_assumption_missing": ("total_cost", "land_cost", "construction_cost", "finance_cost", "other_cost"),
        "pf_structure_missing": ("pf_amount",),
    }
    for item in requests:
        item_id = item.get("itemId")
        if item_id not in required_cells:
            continue
        item["action"] = "review_document"
        locator = {
            "sourceType": "uploaded_document", "archiveId": archive,
            "documentName": matching.get("originalFileName") or matching.get("fileName") or "보관 사업수지",
        }
        cells = [
            value["sourceCell"] for key in required_cells[item_id]
            if isinstance(value := checked_fields.get(key), dict)
            and isinstance(value.get("sourceCell"), str) and value["sourceCell"].strip()
        ]
        item["sourceLocators"] = [
            {**locator, "sourceType": "excel_cell", "cell": cell} for cell in dict.fromkeys(cells)
        ] or [locator]
        if cells and item_id == "pf_structure_missing":
            item["description"] = "원본에서 PF 예산 한도를 확인했습니다. 실제 금액·금리·상환순위는 대출조건표와 대조해 주세요."
        elif cells:
            item["description"] = "원본에서 금액을 찾았습니다. 표시된 셀을 대조해 작업 입력으로 사용할 금액을 확인해 주세요."
        else:
            item["description"] = "보관된 사업수지 원본에서 검토에 사용할 값을 확인해 주세요."


def _agent_requests(
    source: dict[str, Any], pods: list[Any], cached: dict[str, Any], requests: list[dict[str, Any]],
) -> None:
    if any(item["itemId"] == "source_documents_missing" for item in requests):
        return
    by_key = {pod.pod_key: pod for pod in pods}
    for key, record in cached.items():
        if record.get("status") == "failed":
            continue
        result = record.get("result") or {}
        known_requests = [item for item in requests if key in item.get("podKeys", [])]
        descriptions = []
        for finding in record.get("findings") or []:
            if finding.get("severity") in {"blocking", "high"}:
                text = finding.get("recommendedAction") or finding.get("message")
                if text:
                    descriptions.append(str(text))
        legal = result.get("legalPermitReview") or (result.get("legalPod") or {}).get("legalReview") or {}
        descriptions.extend(str(text) for text in legal.get("requiredFollowUps") or [])
        quality = (result.get("developerFeasibility") or {}).get("dataQuality") or {}
        missing = quality.get("missingFields") or (result.get("marketabilityAnalysis") or {}).get("missingRequiredData") or []
        if not (missing or descriptions or record.get("status") == "needs_material"):
            continue
        if known_requests:
            known_requests[0]["agentFollowUps"] = list(dict.fromkeys(descriptions))[:6]
            known_requests[0]["unresolvedFields"] = deepcopy(missing)
            continue
        requests.append({
            "itemId": "agent_input_review_" + key, "category": key, "severity": "high", "requiredFor": [key],
            "description": descriptions[0] if descriptions else "현재 자료에서 이 검토에 필요한 입력을 확인해 주세요.",
            "acceptableSources": by_key[key].required_inputs, "podKeys": [key], "purpose": POD_PURPOSES[key],
            "action": "review_document" if source.get("source_documents") else "provide_material",
            "sourceLocators": [], "agentFollowUps": list(dict.fromkeys(descriptions))[:6],
            "unresolvedFields": deepcopy(missing),
        })


_PUBLIC_LOOKUP_KEYS = {
    "pnu_or_land_ledger_missing": {"parcels"},
    "regulation_data_missing": {"land_use_planning"},
    "land_evidence_missing": {"land_characteristics", "official_land_price"},
    "market_evidence_missing": {"market"},
}


def _settle_collection_orders(orders: list[dict[str, Any]], public_state: dict[str, Any] | None) -> None:
    for request in orders:
        if request.get("action") != "collect_public_evidence" or request.get("status") == "needs_review":
            continue
        relevant = [row for row in (public_state or {}).get("lookups") or []
                    if row["key"] in _PUBLIC_LOOKUP_KEYS.get(request.get("missingItemId"), set())]
        request["lookupKeys"] = [row["key"] for row in relevant]
        request["status"] = next((status for status in ("failed", "deferred", "unavailable", "needs_input", "empty")
                                  if any(row["status"] == status for row in relevant)),
                                 "checked_in_preview" if relevant else "not_enabled")


def run_chief_preflight_review(
    project_id: str, project_data: dict[str, Any], *, workflow_track: str | None = None,
    previous_state: dict[str, Any] | None = None, retry_failed: bool = False,
    allow_public_lookups: bool = True, max_rounds: int = 3, max_executions: int = 18,
    time_budget_seconds: float = 52,
) -> dict[str, Any]:
    """Review partial inputs with real Agents and reuse server-attested prior state."""
    started = monotonic()
    deadline = started + max(0.0, time_budget_seconds)
    track = _workflow_track(project_data, {"workflowTrack": workflow_track})
    revision = source_revision(project_data, track)
    source = _source_projection(project_data)
    # Load optional scoped repository data for the relevant Agents only. The
    # lightweight plan can still attest the core project revision without
    # reading every market case and Parser approval on page load.
    saved_evidence = project_data.get("_chiefPreflightEvidence") or {}
    scoped_revision = stable_digest(saved_evidence) if saved_evidence else None
    permit_options = {key: saved_evidence[key] for key in ("parsedDocuments", "permitEvidenceStatus") if key in saved_evidence}
    if permit_options:
        source["_chiefPermitOptions"] = deepcopy(permit_options)
    if saved_evidence.get("_reviewedMarketEvidence"):
        source["_chiefReviewedMarketEvidence"] = deepcopy(saved_evidence["_reviewedMarketEvidence"])
    if saved_evidence.get("marketEvidenceStatus"):
        source["marketEvidenceStatus"] = saved_evidence["marketEvidenceStatus"]
    plans = _agent_pods(_missing_inputs(source), track)
    coordinator = PodExecutionCoordinator()
    order = coordinator.topological_order(plans)
    dependencies = {pod.pod_key: list(pod.dependencies) for pod in plans}
    old = previous_state if isinstance(previous_state, dict) and previous_state.get("runnerVersion") == RUNNER_VERSION \
        and previous_state.get("workflowTrack") == track else {}
    cached = deepcopy(old.get("pods") or {})
    same_revision = (old.get("sourceRevision") == revision and old.get("allowPublicLookups") == allow_public_lookups
                     and old.get("scopedEvidenceRevision") == scoped_revision)
    total_executions = int(old.get("totalExecutedCount") or 0) if same_revision else 0
    total_rounds = int(old.get("totalRounds") or 0) if same_revision else 0
    max_rounds = max(1, min(int(max_rounds), 3))
    max_executions = max(1, min(int(max_executions), 18))
    queue = deepcopy(old.get("queue") or []) if same_revision else []
    if not queue:
        retry_round = total_rounds + 1 if same_revision and retry_failed else 1
        queue = [{"podKey": key, "round": retry_round} for key in order]
    executed, reused = 0, 0
    rounds: set[int] = set()
    agents: list[dict[str, Any]] = []
    handoffs: list[dict[str, Any]] = []
    attempted: set[tuple[str, str]] = set()
    work_state = {"workOrders": deepcopy(old.get("workOrders") or [])}
    stop = "fixed_point"
    public_state = None
    if allow_public_lookups and monotonic() < deadline:
        # Deferred rounds share the same detached representative-address
        # projection and the same bounded OCR attempt for this request.
        candidate_source = with_mined_representative_address(project_id, source, ocr_deadline=deadline)
        public_state = _collect_public(
            project_id, source, old.get("publicState"), candidate_source=candidate_source,
            retry_failed=retry_failed, deadline=deadline,
        )
        while any(row["status"] == "deferred" for row in public_state["lookups"]) \
                and public_state["attempts"] < 18 and monotonic() < deadline:
            previous_public = public_state
            public_state = _collect_public(
                project_id, source, previous_public, candidate_source=candidate_source,
                retry_failed=False, deadline=deadline,
            )
            if public_state["patch"] == previous_public["patch"] and public_state.get("landTasks") == previous_public.get("landTasks"):
                break
    effective_source = deep_merge(source, (public_state or {}).get("patch") or {})

    while queue:
        item = queue[0]
        key, round_index = item["podKey"], int(item["round"])
        if key not in dependencies:
            queue.pop(0)
            continue
        ancestors = _ancestors(key, dependencies)
        signature = _input_hash(key, effective_source, ancestors, cached, allow_public_lookups)
        previous = cached.get(key) or {}
        unchanged = previous.get("inputHash") == signature
        failed_retry = unchanged and previous.get("status") == "failed" and retry_failed
        if unchanged and not failed_retry:
            reused += 1
            agents.extend({**row, "podKey": key, "round": 0, "reused": True}
                          for row in previous.get("agentExecutions") or [])
            queue.pop(0)
            continue
        if (key, signature) in attempted:
            queue.pop(0)
            continue
        if round_index > max_rounds:
            stop = "round_limit"
            break
        if total_executions >= max_executions:
            stop = "execution_limit"
            break
        if monotonic() >= deadline:
            stop = "time_budget"
            break
        attempts = int(previous.get("attempts") or 0) if unchanged else 0
        if attempts >= max_rounds:
            queue.pop(0)
            continue
        queue.pop(0)
        view = _view_for_pod(key, effective_source, dependencies, cached)
        outcome = _execute_agents(project_id, key, view, allow_public_lookups=allow_public_lookups)
        output_hash = stable_digest(_semantic_output({
            "result": outcome["result"], "patch": outcome["patch"], "status": outcome["status"],
        }))
        row = {**outcome, "inputHash": signature, "outputHash": output_hash, "attempts": attempts + 1}
        cached[key] = row
        attempted.add((key, signature))
        executed += 1
        total_executions += 1
        total_rounds = max(total_rounds, round_index)
        rounds.add(round_index)
        agents.extend({**agent, "podKey": key, "round": round_index, "reused": False}
                      for agent in row["agentExecutions"])
        if previous.get("outputHash") != output_hash:
            for downstream in coordinator.downstream_pods(key, plans):
                envelope = AgentHandoffEnvelope(
                    handoffId="preflight-review:" + stable_digest([revision, key, downstream, output_hash])[:24],
                    workflow="chief-deal-orchestration", handoffType="preflight_agent_result", runId=None,
                    payloadSchema=RUNNER_VERSION, fromAgent=key, toAgent=downstream,
                    status="needs_review" if row["status"] != "completed" else "accepted",
                    payload={"fromPod": key, "toPod": downstream, "analysisOnly": True,
                             "inputHash": signature, "outputHash": output_hash,
                             "basis": "domain_analysis", "reportEligible": False,
                             "acceptedResultKeys": list(row.get("patch") or {})},
                    evidenceIds=list((row["result"].get("review") or {}).get("inputEvidenceIds") or []),
                    createdAt=datetime.now(timezone.utc).isoformat(),
                )
                handoffs.append(envelope.model_dump(by_alias=True))
                if not any(queued["podKey"] == downstream for queued in queue):
                    queue.append({"podKey": downstream, "round": round_index + 1})
        review = outcome["result"].get("review") or {}
        orders = route_review_work_orders(
            review=review,
            artifact={"projectId": project_id, "artifactKey": review.get("sourceArtifactKey"),
                      "inputHash": signature, "outputHash": output_hash},
            missing=_missing_inputs(effective_source), state=work_state,
            now=datetime.now(timezone.utc).isoformat(),
        ) if review else []
        for request in [*orders, *(outcome.get("workOrders") or [])]:
            target = request.get("podKey")
            if target in dependencies and request.get("action") == "rerun_pod" \
                    and not any(queued["podKey"] == target for queued in queue):
                queue.append({"podKey": target, "round": round_index + 1})

    _settle_collection_orders(work_state["workOrders"], public_state)
    final = run_chief_pod_preflight(
        project_id, effective_source, workflow_track=track, allow_public_lookups=False,
        reviewed_pnus=frozenset((public_state or {}).get("reviewedPnus") or []),
    )
    if public_state:
        final["publicLookups"] = public_state["lookups"]
    deferred_public = [lookup for lookup in (public_state or {}).get("lookups") or []
                       if lookup["status"] == "deferred"]
    for lookup in deferred_public:
        if not any(item["podKey"] == lookup["podKey"] for item in queue):
            queue.append({"podKey": lookup["podKey"], "round": max(1, total_rounds + 1)})
    if deferred_public:
        stop = "execution_limit" if public_state["attempts"] >= 18 else "time_budget"
    pending = list(dict.fromkeys(item["podKey"] for item in queue))
    _agent_requests(effective_source, plans, cached, final["materialRequests"])
    source_replay = ((cached.get("feasibility_cashflow") or {}).get("result") or {}).get("sourceCashFlowReview")
    _draft_review_links(source, final["materialRequests"], source_replay)
    for pod in final["pods"]:
        record = cached.get(pod["podKey"]) or {}
        pod["executionStatus"] = "pending" if pod["podKey"] in pending else record.get("status", "pending")
        pod["agentExecutions"] = record.get("agentExecutions") or []
        pod["reviewFindings"] = record.get("findings") or []
        for field in ("unsupportedTasks", "supportScope", "statutoryCostReview",
                      "sourceCashFlowReview", "sourceCashFlowFundingReview", "marketPriceBenchmarkReview"):
            if record.get("result", {}).get(field):
                pod[field] = record["result"][field]
    failures = [lookup for lookup in (public_state or {}).get("lookups") or []
                if lookup["status"] == "failed"]
    agent_failures = [key for key in order if (cached.get(key) or {}).get("status") == "failed"]
    failed = list(dict.fromkeys([*agent_failures, *(lookup["podKey"] for lookup in failures)]))
    can_run_available_pods = bool(
        failures and not pending and not agent_failures
        and not any(item["itemId"] == "source_documents_missing" for item in final["materialRequests"])
        and any(record.get("status") == "completed" for record in cached.values())
    )
    if pending:
        status = "limit_reached"
    elif failed:
        status, stop = "retry_needed", "agent_error" if not failures else "public_lookup_error"
    elif final["materialRequests"]:
        status, stop = "needs_material", "user_material_required"
    else:
        status, stop = "stable", "fixed_point"
    made_progress = executed > 0 or (public_state is not None and public_state != old.get("publicState"))
    can_continue = bool(pending and stop == "time_budget" and made_progress and total_executions < max_executions
                        and min(item["round"] for item in queue) <= max_rounds)
    can_retry_failed = bool(failed and total_executions < max_executions and total_rounds < max_rounds)
    for item in final["materialRequests"]:
        related_keys = _PUBLIC_LOOKUP_KEYS.get(item["itemId"], set())
        lookup_statuses = {lookup["status"] for lookup in final["publicLookups"] if lookup["key"] in related_keys}
        item["nextActor"] = "pod" if (
            ("deferred" in lookup_statuses and can_continue)
            or ("failed" in lookup_statuses and can_retry_failed)
        ) else "user"
        for lookup_status in ("failed", "deferred", "needs_input", "unavailable", "empty", "checked", "available"):
            if lookup_status in lookup_statuses:
                item["lookupStatus"] = lookup_status
                break
    final["handoffs"].extend(handoffs)
    final["inputRevision"] = revision
    final["reviewLoop"] = {
        "runnerVersion": RUNNER_VERSION, "status": status, "stopReason": stop,
        "executedCount": executed, "reusedCount": reused, "rounds": len(rounds), "agents": agents,
        "totalExecutedCount": total_executions, "totalRounds": total_rounds,
        "executionBudget": max_executions, "roundBudget": max_rounds,
        "pendingPodKeys": pending, "failedPodKeys": failed, "canContinue": can_continue,
        "publicLookupFailures": failures, "materialRequestsFinal": not pending and not failed,
        "canRunAvailablePods": can_run_available_pods,
        "canRetryFailed": can_retry_failed,
    }
    final["resumeState"] = {
        "runnerVersion": RUNNER_VERSION, "sourceRevision": revision, "workflowTrack": track,
        "scopedEvidenceRevision": scoped_revision,
        "allowPublicLookups": allow_public_lookups, "pods": cached, "queue": queue,
        "pendingPodKeys": pending, "totalExecutedCount": total_executions, "totalRounds": total_rounds,
        "publicState": public_state, "workOrders": work_state["workOrders"],
    }
    return final

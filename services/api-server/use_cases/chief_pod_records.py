from __future__ import annotations

"""Persistence payload builders for Chief Pod execution.

These adapters never calculate financial values. They index deterministic Pod
outputs, preserve their source locators, and create typed communication records.
"""

import hashlib
from copy import deepcopy
import json
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List
from uuid import uuid4

from schemas.orchestration import AgentHandoffEnvelope
from agents.development_feasibility_agent import DEVELOPMENT_FEASIBILITY_AGENT_VERSION
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.development_feasibility import development_feasibility_input_basis
from use_cases.statutory_cost_review import STATUTORY_COST_REVIEW_VERSION, build_statutory_cost_review
from use_cases.pf_structure import PF_STRUCTURE_CALCULATION_VERSION, build_pf_structure_input
from use_cases.calculation_run_capture import (
    scenario_engine_run_payloads,
    stress_test_run_payload,
)


_LAND_CONSTRAINT_KEYS = (
    "land", "site", "pnu", "landLedger", "land_ledger", "land_acquisition", "land_acquisition_ratio",
    "landEvidence", "land_evidence", "regulation", "zoning", "regulatoryConstraintSnapshot",
    "regulatory_constraint_snapshot", "siteParcelSnapshotId", "site_parcel_snapshot_id",
)

_DOCUMENT_KEYS = ("source_documents", "sourceDocuments", "parsedFacts", "parsed_facts")
_DEVELOPABILITY_KEYS = (
    "feasibility_input", "returnMetrics", "marketability", "marketabilityAnalysis",
)

_POD_INPUT_KEYS: Dict[str, tuple[str, ...]] = {
    "land_legal": (
        *_LAND_CONSTRAINT_KEYS, *_DOCUMENT_KEYS, *_DEVELOPABILITY_KEYS,
        "project", "assetType", "architectural_plan", "schedule", "project_schedule",
        "businessEvents", "business_events", "covenants", "legalContext", "legal_context",
        "parserApprovedInputBindings", "landLedgerSources",
    ),
    "market_product": (
        *_LAND_CONSTRAINT_KEYS, *_DOCUMENT_KEYS,
        "project", "assetType", "asset_type", "architectural_plan",
        "market", "marketEvidence", "market_evidence", "document_market_evidence",
        "documentMarketEvidence", "rental_assumptions", "rentalAssumptions", "product_mix",
        "productMix", "buildableEnvelope", "parserApprovedInputBindings",
    ),
    "cost_schedule": (
        *_DOCUMENT_KEYS, "costs", "legalPermitReview", "parserApprovedInputBindings",
    ),
    "feasibility_cashflow": (
        *_DOCUMENT_KEYS, "id", "feasibilityStudyV2Draft", "feasibilityInputReview",
        "landLedger", "land_ledger", "landEvidence", "regulatoryConstraintSnapshot",
        "buildableEnvelope", "marketabilityAnalysis", "marketEvidenceReview", "costSchedule",
        "legalPermitReview", "parserApprovedInputBindings",
    ),
    "pf_credit": (
        "pf_structure",
        "pfStructure",
        "cashFlowRunResult",
        "scenariosEvaluation",
        "marketabilityAnalysis",
        "landEvidence",
        "adoptedRestructuringCures",
        "legalPermitReview",
        "regulatoryConstraintSnapshot",
        "buildableEnvelope",
    ),
    "public_policy": (
        *_LAND_CONSTRAINT_KEYS, *_DOCUMENT_KEYS, *_DEVELOPABILITY_KEYS,
        "legalContext", "legalPermitReview", "publicContribution", "public_contribution", "policy",
    ),
}

_POD_OPTION_KEYS = {
    "land_legal": (
        "landLedgerOptions", "autoEnrichLand", "forceRefreshLandEvidence",
        "officialLandPriceBaseYear", "parsedDocuments", "lawContext", "law_context",
        "permitEvidenceStatus",
    ),
    "market_product": ("_reviewedMarketEvidence", "allowPlanningBenchmark", "podAiReviewMode", "pod_ai_review_mode"),
}


def stable_digest(value: Any) -> str:
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def pod_input_snapshot(
    pod_key: str,
    project_data: Dict[str, Any],
    dependency_artifacts: Dict[str, Any] | None = None,
    *,
    options: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    snapshot = {
        key: project_data.get(key)
        for key in _POD_INPUT_KEYS.get(pod_key, ())
        if project_data.get(key) is not None
    }
    snapshot["dependencyArtifacts"] = dependency_artifacts or {}
    snapshot["activeAssumptionOverrides"] = project_data.get("activeAssumptionOverrides") or []
    analysis_options = {key: options[key] for key in _POD_OPTION_KEYS.get(pod_key, ()) if options and key in options}
    if analysis_options:
        snapshot["analysisOptions"] = analysis_options
    if pod_key in {"cost_schedule", "feasibility_cashflow", "market_product"}:
        snapshot["developmentFeasibilityVersion"] = DEVELOPMENT_FEASIBILITY_AGENT_VERSION
        snapshot["developmentFeasibilityInput"] = development_feasibility_input_basis(
            project_data, options if pod_key == "cost_schedule" else None,
        )
    if pod_key in {"land_legal", "cost_schedule", "feasibility_cashflow"}:
        snapshot["statutoryCostReviewVersion"] = STATUTORY_COST_REVIEW_VERSION
    if pod_key in {"cost_schedule", "feasibility_cashflow"}:
        snapshot["statutoryCostEvidenceProjection"] = build_statutory_cost_review(
            project_data, legal_review={},
        )
    if pod_key == "feasibility_cashflow":
        metadata = project_data.get("_meta")
        if isinstance(metadata, dict):
            if "parsing_source" in metadata:
                snapshot["parsingSource"] = metadata["parsing_source"]
            if isinstance(project_data.get("feasibilityStudyV2Draft"), dict):
                snapshot["workbookCandidateRegistration"] = {
                    key: metadata[key] for key in (
                        "feasibilityWorkbookCandidates", "latestFeasibilityWorkbookCandidateId",
                    ) if key in metadata
                }
        # The calculation records the saved reviews of working inputs, including
        # provenance changes where the numeric inputs themselves are unchanged.
        from use_cases.feasibility_workbook_llm import feasibility_review_state

        review = feasibility_review_state(project_data)
        snapshot["workingInputReviews"] = {
            key: review[key] for key in ("fieldReviews", "termReviews")
        }
    if pod_key == "pf_credit":
        # Risk/credit agents consume the project as well as the PF request.
        # Exclude only the orchestration bookkeeping that this run itself writes.
        snapshot["pfReviewInput"] = {key: value for key, value in project_data.items()
                                     if key != "chief_orchestration_state"}
        snapshot["pfStructureCalculationVersion"] = PF_STRUCTURE_CALCULATION_VERSION
        snapshot["pfStructureInput"] = build_pf_structure_input(project_data, options)
        snapshot["scenarioOptions"] = {key: (options or {}).get(key) for key in
            ("productMix", "pfStructure", "tranches", "totalRevenue", "total_revenue", "units", "scenarioDrivers", "waterfallRule")
            if key in (options or {})}
    # Executors mutate their working project. Retain the exact pre-execution
    # values whose hash is recorded in the calculation and handoff ledgers.
    return deepcopy(snapshot)


def _iter_numeric_metrics(value: Any, path: str = "result") -> Iterable[Dict[str, Any]]:
    if isinstance(value, dict):
        explicit_locator = value.get("sourceLocator") or value.get("source_locator")
        for key, child in value.items():
            if key in {"sourceLocator", "source_locator", "sourceLocators", "source_locators"}:
                continue
            child_path = f"{path}.{key}"
            if isinstance(child, bool):
                continue
            if isinstance(child, (int, float)):
                yield {
                    "key": child_path,
                    "value": child,
                    "sourceLocator": explicit_locator
                    or {"sourceType": "chief_pod_artifact", "path": child_path},
                }
            elif isinstance(child, (dict, list)):
                yield from _iter_numeric_metrics(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            if isinstance(child, (dict, list)):
                yield from _iter_numeric_metrics(child, f"{path}[{index}]")


def _risk_issues(value: Any) -> List[Dict[str, Any]]:
    risks: List[Dict[str, Any]] = []
    if not isinstance(value, dict):
        return risks
    for key in ("riskFlags", "risk_flags", "riskIssues", "risk_issues"):
        rows = value.get(key)
        if isinstance(rows, list):
            risks.extend(row for row in rows if isinstance(row, dict))
    return risks


def _evidence_ids(value: Any) -> List[str]:
    found: List[str] = []

    def visit(node: Any) -> None:
        if isinstance(node, dict):
            for key, child in node.items():
                if key in {"evidenceId", "sourceUrlOrEvidenceId"} and child:
                    found.append(str(child))
                elif key in {"evidenceIds", "inputEvidenceIds"} and isinstance(child, list):
                    found.extend(str(item) for item in child if item)
                elif isinstance(child, (dict, list)):
                    visit(child)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(value)
    return list(dict.fromkeys(found))


def _assumption_ids(value: Any) -> List[str]:
    found: List[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"assumptionId"} and child:
                found.append(str(child))
            elif key in {"assumptionIds", "inputAssumptionIds"} and isinstance(child, list):
                found.extend(str(item) for item in child if item)
            elif isinstance(child, (dict, list)):
                found.extend(_assumption_ids(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_assumption_ids(child))
    return list(dict.fromkeys(found))


def _generic_calculation_record(
    *,
    project_id: str,
    pod_key: str,
    artifact_key: str,
    engine_key: str,
    result: Dict[str, Any],
    input_snapshot: Dict[str, Any],
    engine_version: str | None = None,
    artifact_ref: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "projectId": project_id,
        "calculationRunId": f"calc:{engine_key}:{uuid4()}",
        "engineKey": engine_key,
        "engineVersion": engine_version or str(result.get("engineVersion") or f"{engine_key}-v1"),
        "status": "completed",
        "inputEvidenceIds": _evidence_ids(input_snapshot),
        "assumptionIds": _assumption_ids(input_snapshot),
        "outputMetrics": list(_iter_numeric_metrics(result)),
        "riskIssues": _risk_issues(result),
        "inputSnapshot": deepcopy(input_snapshot),
        "resultSnapshot": deepcopy(result),
        "artifactRef": artifact_ref
        or {"artifactKey": artifact_key, "podKey": pod_key, "section": engine_key},
        "sourceLocator": {
            "sourceType": "chief_pod_artifact",
            "artifactKey": artifact_key,
            "podKey": pod_key,
            "engineKey": engine_key,
        },
        "inputHash": stable_digest(input_snapshot),
        "outputHash": stable_digest(result),
        "createdAt": now,
        "updatedAt": now,
    }


def calculation_records_for_pod(
    *,
    project_id: str,
    pod_key: str,
    artifact_key: str,
    artifact: Dict[str, Any],
    input_snapshot: Dict[str, Any],
    project_data: Dict[str, Any],
    run_id: str | None = None,
    agent_run_id: str | None = None,
) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if pod_key == "feasibility_cashflow":
        feasibility = artifact.get("developerFeasibility")
        if isinstance(feasibility, dict):
            records.append(
                _generic_calculation_record(
                    project_id=project_id,
                    pod_key=pod_key,
                    artifact_key=artifact_key,
                    engine_key="development_feasibility",
                    result=feasibility,
                    input_snapshot=input_snapshot.get("developmentFeasibilityInput", input_snapshot),
                )
            )
        cash_flow = artifact.get("cashFlowRunResult")
        if isinstance(cash_flow, dict):
            request = artifact.get("cashFlowRunRequest")
            if not isinstance(request, dict) or request.get("requestType") != "cash_flow_run_request_v1":
                raise ValueError("현금흐름 계산의 실제 실행 입력이 없어 계산 기록을 저장할 수 없습니다.")
            request = deepcopy(request)
            digest = financial_input_hash(request)
            record = _generic_calculation_record(
                project_id=project_id,
                pod_key=pod_key,
                artifact_key=artifact_key,
                engine_key="cash_flow_engine",
                result=deepcopy(cash_flow),
                input_snapshot={**request, "financialInputHash": digest},
            )
            record["financialInputHash"] = digest
            if run_id:
                record["sourceLocator"]["runId"] = run_id
            if agent_run_id:
                record["sourceLocator"]["agentRunId"] = agent_run_id
            records.append(record)

    if pod_key == "pf_credit":
        def captured_request(key: str) -> Dict[str, Any]:
            request = artifact.get(key)
            if not isinstance(request, dict) or not request:
                raise ValueError(f"PF Pod 실행 입력 {key}이 없어 계산 이력을 연결할 수 없습니다.")
            return deepcopy(request)

        pf_structure = artifact.get("pfStructure")
        if isinstance(pf_structure, dict):
            records.append(
                _generic_calculation_record(
                    project_id=project_id,
                    pod_key=pod_key,
                    artifact_key=artifact_key,
                    engine_key="pf_structure",
                    result=pf_structure,
                    input_snapshot=captured_request("pfStructureInput"),
                )
            )
        scenario_dump = artifact.get("scenariosEvaluation")
        if isinstance(scenario_dump, dict):
            for payload in scenario_engine_run_payloads(scenario_dump):
                records.append(
                    _generic_calculation_record(
                        project_id=project_id,
                        pod_key=pod_key,
                        artifact_key=artifact_key,
                        engine_key=str(payload["engineKey"]),
                        engine_version=str(payload["engineVersion"]),
                        result=payload["result"],
                        input_snapshot=captured_request("scenarioRunRequest"),
                        artifact_ref={
                            **(payload.get("artifactRef") or {}),
                            "artifactKey": artifact_key,
                            "podKey": pod_key,
                        },
                    )
                )
        # A project's previous stress result is not a calculation from this Pod.
        stress = artifact.get("stressTest")
        if isinstance(stress, dict):
            payload = stress_test_run_payload(stress)
            records.append(
                _generic_calculation_record(
                    project_id=project_id,
                    pod_key=pod_key,
                    artifact_key=artifact_key,
                    engine_key=str(payload["engineKey"]),
                    engine_version=str(payload["engineVersion"]),
                    result=payload["result"],
                    input_snapshot=captured_request("stressTestRequest"),
                    artifact_ref={
                        **(payload.get("artifactRef") or {}),
                        "artifactKey": artifact_key,
                        "podKey": pod_key,
                    },
                )
            )
    for record in records:
        if pod_key == "pf_credit" or record["engineKey"] == "cash_flow_engine":
            record["inputDigest"] = {"capturePolicy": "effective_request_v1"}
        if run_id:
            record["sourceLocator"]["runId"] = run_id
        if agent_run_id:
            record["sourceLocator"]["agentRunId"] = agent_run_id
    return records


def build_pod_handoffs(
    *,
    project_id: str,
    pod_key: str,
    artifact_key: str,
    downstream_pods: Iterable[str],
    artifact: Dict[str, Any],
    calculation_run_ids: Iterable[str],
    input_hash: str,
    output_hash: str,
    run_id: str | None = None,
) -> List[Dict[str, Any]]:
    now = datetime.now(timezone.utc).isoformat()
    evidence_ids = _evidence_ids(artifact)
    handoffs: List[Dict[str, Any]] = []
    for target in downstream_pods:
        envelope = AgentHandoffEnvelope(
            handoffId=f"handoff:{pod_key}:{target}:{uuid4()}",
            workflow="chief-deal-orchestration",
            runId=run_id,
            handoffType="pod_artifact_ready",
            fromAgent=pod_key,
            toAgent=str(target),
            status="created",
            payloadSchema="realytics-chief-pod-handoff-payload-v1",
            payload={
                "projectId": project_id,
                "sourceArtifactKey": artifact_key,
                "calculationRunIds": list(calculation_run_ids),
                "inputHash": input_hash,
                "outputHash": output_hash,
            },
            evidenceIds=evidence_ids,
            confidence=1.0,
            requiresHumanReview=False,
            createdAt=now,
            progressImpact={"unblocks": [str(target)]},
        )
        handoffs.append(envelope.model_dump(by_alias=True))
    return handoffs

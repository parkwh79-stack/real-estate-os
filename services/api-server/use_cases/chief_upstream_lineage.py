"""Resolve and verify the immutable inputs supplied by upstream Chief Pods."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from schemas.orchestration import AgentPodPlan
from use_cases.chief_pod_records import pod_input_snapshot, stable_digest
from use_cases.pod_execution_coordinator import READY_STATUSES


CHIEF_UPSTREAM_BINDING_VERSION = "chief-pod-upstream-binding-v1"
SavedRecordLoader = Callable[[str], dict[str, Any] | None]


class PodUpstreamArtifactError(ValueError):
    """The selected upstream record cannot establish the current execution basis."""

    def __init__(self, pod_key: str, dependency_pod_key: str, reason: str):
        self.pod_key = pod_key
        self.dependency_pod_key = dependency_pod_key
        self.reason = reason
        super().__init__("저장된 선행 검토와 계산의 연결을 확인할 수 없습니다. 해당 선행 검토를 다시 실행해 주세요.")


# Only known outputs can cross into another Pod. Working inputs, approved
# assumptions, selected evidence and financial adoption decisions stay outside.
_UPSTREAM_PROJECTION_FIELDS = {
    "land_legal": {
        "landAgentReview": "landAgentReview",
        "legalPermitReview": "legalPermitReview",
        "buildableEnvelope": "buildableEnvelope",
        "developabilityScore": "developabilityScore",
    },
    "market_product": {
        "marketEvidenceReview": "marketEvidenceReview",
        "marketabilityAnalysis": "marketabilityAnalysis",
        "marketability": "marketabilityAnalysis",
        "marketProductDepth": "marketProductDepth",
        "productPlanning": "productPlanning",
    },
    "feasibility_cashflow": {
        "developerFeasibility": "developerFeasibility",
        "feasibility": "feasibility",
        "cashFlowRunResult": "cashFlowRunResult",
        "cashFlowBasisReview": "cashFlowBasisReview",
        "returnMetrics": "returnMetrics",
    },
    "pf_credit": {
        "pfStructureAnalysis": "pfStructure",
        "scenariosEvaluation": "scenariosEvaluation",
        "riskRegister": "riskRegister",
        "creditReviewDecision": "creditReviewDecision",
        "covenantEod": "covenantEod",
    },
}
_CALCULATION_RESULT_FIELDS = {
    "development_feasibility": "developerFeasibility",
    "cash_flow_engine": "cashFlowRunResult",
    "pf_structure": "pfStructure",
}


def resolve_chief_upstream(
    project_id: str,
    target: AgentPodPlan,
    pods: Sequence[AgentPodPlan],
    pod_runs: dict[str, dict[str, Any]],
    artifact_loader: SavedRecordLoader,
    calculation_loader: SavedRecordLoader,
    *,
    current_project: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return current ancestry and its exact outputs, in dependency order."""
    by_key = {pod.pod_key: pod for pod in pods}
    ancestry: dict[str, Any] = {}
    projections: dict[str, Any] = {}
    if target.pod_key == "pf_credit":
        # Tracks may legitimately have fewer prerequisites. A separate,
        # unbound calculation still must not become part of PF risk review.
        projections.update(
            (field, None)
            for pod in ("land_legal", "market_product", "feasibility_cashflow")
            for field in _UPSTREAM_PROJECTION_FIELDS[pod]
        )

    def resolve(key: str) -> None:
        if key in ancestry:
            return
        expected_ancestors = by_key[key].dependencies
        for parent in expected_ancestors:
            resolve(parent)

        run = pod_runs.get(key) or {}
        if run.get("status") not in READY_STATUSES:
            raise PodUpstreamArtifactError(target.pod_key, key, "upstream_not_current")
        keys = run.get("artifactKeys") or []
        if not isinstance(keys, list) or len(keys) != 1 or not isinstance(keys[0], str) or not keys[0]:
            raise PodUpstreamArtifactError(target.pod_key, key, "artifact_reference_missing")
        artifact = artifact_loader(keys[0])
        if not isinstance(artifact, dict):
            raise PodUpstreamArtifactError(target.pod_key, key, "artifact_missing")
        snapshot = artifact.get("inputSnapshot")
        result = artifact.get("result")
        if not (
            artifact.get("artifactKey") == keys[0]
            and str(artifact.get("projectId")) == str(project_id)
            and artifact.get("podKey") == key
            and isinstance(snapshot, dict)
            and isinstance(result, dict)
            and artifact.get("inputHash") == run.get("inputHash") == stable_digest(snapshot)
            and artifact.get("outputHash") == run.get("outputHash") == stable_digest(result)
        ):
            raise PodUpstreamArtifactError(target.pod_key, key, "artifact_identity_mismatch")
        recorded_parents = snapshot.get("dependencyArtifacts") or {}
        if (
            snapshot.get("upstreamBindingVersion") != CHIEF_UPSTREAM_BINDING_VERSION
            or recorded_parents != {parent: ancestry[parent] for parent in expected_ancestors}
        ):
            raise PodUpstreamArtifactError(target.pod_key, key, "artifact_ancestry_changed")

        if current_project is not None and key in {"cost_schedule", "feasibility_cashflow"}:
            # An intact artifact can still be stale after editing project inputs
            # outside Chief. Compare the saved effective input independently of
            # previous result projections and the current PF request overrides.
            current = pod_input_snapshot(key, current_project)
            basis_fields = (
                "developmentFeasibilityInput", "costs", "activeAssumptionOverrides",
                "workingInputReviews", "feasibilityStudyV2Draft",
                "workbookCandidateRegistration",
            )
            if any(snapshot.get(field) != current.get(field) for field in basis_fields):
                raise PodUpstreamArtifactError(target.pod_key, key, "upstream_business_inputs_changed")

        runtime_id = (artifact.get("domainAgentRuntime") or {}).get("agentRunId")
        calculation_ids = run.get("calculationRunIds") or []
        if not isinstance(calculation_ids, list) or calculation_ids != (artifact.get("calculationRunIds") or []):
            raise PodUpstreamArtifactError(target.pod_key, key, "calculation_reference_mismatch")
        calculations_by_engine: dict[str, dict[str, Any]] = {}
        for calculation_id in calculation_ids:
            if not isinstance(calculation_id, str) or not calculation_id:
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_reference_mismatch")
            calculation = calculation_loader(calculation_id)
            if not isinstance(calculation, dict):
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_missing")
            locator = calculation.get("sourceLocator") or {}
            calculation_input = calculation.get("inputSnapshot")
            calculation_output = calculation.get("resultSnapshot")
            engine = calculation.get("engineKey")
            if not (
                calculation.get("calculationRunId") == calculation_id
                and str(calculation.get("projectId")) == str(project_id)
                and calculation.get("status") == "completed"
                and isinstance(locator, dict)
                and locator.get("sourceType") == "chief_pod_artifact"
                and locator.get("artifactKey") == keys[0]
                and locator.get("podKey") == key
                and isinstance(engine, str)
                and locator.get("engineKey") == engine
                and (not runtime_id or (key != "pf_credit" and engine != "cash_flow_engine")
                     or locator.get("agentRunId") == runtime_id)
                and engine not in calculations_by_engine
                and isinstance(calculation_input, dict)
                and isinstance(calculation_output, dict)
                and calculation.get("inputHash") == stable_digest(calculation_input)
                and calculation.get("outputHash") == stable_digest(calculation_output)
                and (engine not in _CALCULATION_RESULT_FIELDS
                     or calculation_output == result.get(_CALCULATION_RESULT_FIELDS[engine]))
            ):
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_identity_mismatch")
            calculations_by_engine[engine] = calculation

        if key == "feasibility_cashflow" and result.get("developerFeasibility") is not None:
            development = calculations_by_engine.get("development_feasibility")
            development_input = snapshot.get("developmentFeasibilityInput", snapshot)
            if not development or development["inputSnapshot"] != development_input:
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_input_mismatch")
        cash_flow = calculations_by_engine.get("cash_flow_engine")
        if key == "feasibility_cashflow" and result.get("cashFlowRunResult") is not None:
            if not cash_flow:
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_missing")
            captured_request = {name: value for name, value in cash_flow["inputSnapshot"].items()
                                if name != "financialInputHash"}
            if captured_request != result.get("cashFlowRunRequest"):
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_input_mismatch")
        if key == "pf_credit" and result.get("pfStructure") is not None:
            pf_run = calculations_by_engine.get("pf_structure")
            if not pf_run or pf_run["inputSnapshot"] != result.get("pfStructureInput"):
                raise PodUpstreamArtifactError(target.pod_key, key, "calculation_input_mismatch")

        ancestry[key] = {
            "status": run["status"],
            "artifactKeys": keys,
            "calculationRunIds": calculation_ids,
            "outputHash": artifact["outputHash"],
        }
        if key == "cost_schedule":
            projections["costSchedule"] = result
        for field, result_field in _UPSTREAM_PROJECTION_FIELDS.get(key, {}).items():
            projections[field] = result.get(result_field)

    for dependency in target.dependencies:
        resolve(dependency)
    return ancestry, projections

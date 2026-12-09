"""Smart re-analysis after new evidence (upload) — P0 wiring.

When additional material is uploaded to a project that was **already analyzed**,
this re-runs the pods that still need work — the blocked / not-yet-completed pods
plus the pods the new document type feeds — so the new evidence can unblock them.

The caller supplies the validated runner and persistence sinks. Newly dirtied
downstream Pods are consumed in bounded rounds; unresolved work stays visible.

Non-fabricating: a pod that still lacks evidence stays ``blocked`` honestly.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

ALL_PODS = ["land_legal", "market_product", "cost_schedule", "feasibility_cashflow", "pf_credit", "public_policy"]

# New document type → pods it directly feeds (so they re-run even if once completed).
_DOC_TYPE_PODS: Dict[str, List[str]] = {
    "land_ledger": ["land_legal"],
    "land_ledger_import": ["land_legal"],
    "registry": ["land_legal"],
    "land_evidence": ["land_legal"],
    "feasibility_workbook": ["feasibility_cashflow", "cost_schedule"],
    "feasibility_workbook_validate": ["feasibility_cashflow", "cost_schedule"],
    "market_evidence": ["market_product"],
    "market_evidence_attach": ["market_product"],
    "market": ["market_product"],
    "business_plan": ["land_legal", "market_product", "feasibility_cashflow"],
    "permit": ["land_legal"],
    "permit_document": ["land_legal"],
    "basic_architectural_plan": ["land_legal", "feasibility_cashflow"],
    "term_sheet": ["feasibility_cashflow", "pf_credit"],
    "loan_agreement": ["feasibility_cashflow", "pf_credit"],
    "investment_committee_memo": ["land_legal", "market_product", "feasibility_cashflow", "pf_credit"],
}


def affected_pods_for_document(document_type: Optional[str]) -> List[str]:
    return list(_DOC_TYPE_PODS.get(str(document_type or "").strip().lower(), []))


def _pod_state(project: Dict[str, Any], pod: str) -> Dict[str, Any]:
    return (project.get("chief_orchestration_state") or {}).get("podRuns", {}).get(pod) or {}


def _execution_status(result: Any, current: Dict[str, Any], previous: Dict[str, Any]) -> str:
    """An exception-free call is not proof of a new successful execution."""
    returned = result.get("status") if isinstance(result, dict) else None
    statuses = {returned, current.get("status")} - {None, ""}
    for status in ("failed", "blocked", "needs_recalculation", "awaiting_review", "pending_review", "running"):
        if status in statuses:
            return status
    if "completed" not in statuses:
        return "awaiting_result"
    if current and current == previous:
        replayed_key = result.get("reusedPodArtifact") if isinstance(result, dict) else None
        # A prior completion counts only when this request proved an exact replay.
        if not replayed_key or replayed_key not in (current.get("artifactKeys") or []):
            return "needs_recalculation"
    return "completed"


def reanalyze_after_evidence_use_case(
    project_id: str,
    project_data: Dict[str, Any],
    *,
    completed_pod_keys: Optional[Set[str]] = None,
    changed_document_types: Optional[List[str]] = None,
    options: Optional[Dict[str, Any]] = None,
    run_pod: Optional[Callable[..., Dict[str, Any]]] = None,
    artifact_sink: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    review_sink: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    event_sink: Optional[Callable[[Dict[str, Any]], None]] = None,
    calculation_sink: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    handoff_sink: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    max_recalculation_rounds: int = 2,
) -> Dict[str, Any]:
    """Re-run the still-open + document-affected pods after new evidence arrives."""
    completed = set(completed_pod_keys or set())
    options = options or {}
    from use_cases.chief_deal_orchestration import (
        PodUpstreamArtifactError,
        chief_pod_execution_order,
        run_chief_deal_pod_use_case,
    )
    from use_cases.pod_execution_coordinator import PodDependencyError

    runner = run_pod or run_chief_deal_pod_use_case
    order = chief_pod_execution_order(project_data, options)
    affected = {
        pod for document_type in changed_document_types or []
        for pod in affected_pods_for_document(document_type)
    }
    current_runs = (project_data.get("chief_orchestration_state") or {}).get("podRuns") or {}
    if not completed and not affected and not current_runs:
        return {
            "schemaVersion": "realytics-reanalyze-on-evidence-v1",
            "triggered": False, "reason": "no_prior_analysis", "targets": [], "rows": [],
        }

    targets = [
        pod for pod in order if pod in affected or pod not in completed
        or (current_runs.get(pod) or {}).get("status") in {"blocked", "failed", "needs_recalculation"}
    ]
    if not targets and not changed_document_types:
        # A manual request with no document delta revalidates existing results.
        # Exact-input durable replays reuse the previous computation.
        targets = [pod for pod in order if pod in completed]
    if not targets:
        return {
            "schemaVersion": "realytics-reanalyze-on-evidence-v1",
            "triggered": False, "reason": "no_affected_pods", "targets": [], "rows": [],
        }

    rows: List[Dict[str, Any]] = []
    attempted = set()

    def set_stale(pod: str, status: str, *, attempted: bool = True) -> None:
        # Preserve historical results and invalidate their use as a prerequisite.
        runs = project_data.setdefault("chief_orchestration_state", {}).setdefault("podRuns", {})
        run = runs.setdefault(pod, {"podKey": pod})
        run["status"] = status
        if attempted:
            run["blockedAt"] = datetime.now(timezone.utc).isoformat()

    def execute(pod: str) -> None:
        attempted.add(pod)
        previous = deepcopy(_pod_state(project_data, pod))
        before = previous.get("status") or ("completed" if pod in completed else "blocked")
        reason = None
        reused = False
        try:
            result = runner(
                project_id, pod, project_data, options,
                artifact_sink=artifact_sink,
                review_sink=review_sink,
                event_sink=event_sink,
                calculation_sink=calculation_sink,
                handoff_sink=handoff_sink,
            )
            after = _execution_status(result, _pod_state(project_data, pod), previous)
            reused = after == "completed" and isinstance(result, dict) and bool(result.get("reusedPodArtifact"))
        except PodUpstreamArtifactError as error:
            set_stale(error.dependency_pod_key, "needs_recalculation", attempted=False)
            set_stale(pod, "needs_recalculation")
            after, reason = "needs_recalculation", "pod_upstream_artifact_unverified"
        except PodDependencyError as error:
            waiting_for_rerun = any(
                error.gate.dependency_statuses[key] == "needs_recalculation"
                for key in error.gate.incomplete_dependencies
            )
            after, reason = (
                "needs_recalculation" if waiting_for_rerun else "blocked",
                "pod_dependencies_incomplete",
            )
            set_stale(pod, after)
        except ValueError:
            set_stale(pod, "blocked")
            after, reason = "blocked", "pod_input_validation_failed"
        except Exception:
            set_stale(pod, "failed")
            after, reason = "failed", "pod_execution_failed"
        row = {"pod": pod, "before": before, "after": after}
        if reused:
            row["reused"] = True
        if reason:
            row["reason"] = reason
        rows.append(row)

    for pod in targets:
        execute(pod)

    # Re-read invalidations after each pass and retry in the selected track order.
    for _ in range(max(0, min(int(max_recalculation_rounds), 5))):
        runs = (project_data.get("chief_orchestration_state") or {}).get("podRuns") or {}
        pending = [pod for pod in order if (runs.get(pod) or {}).get("status") == "needs_recalculation"]
        if not pending:
            break
        for pod in pending:
            execute(pod)

    latest_rows = {row["pod"]: row for row in rows}
    runs = (project_data.get("chief_orchestration_state") or {}).get("podRuns") or {}
    # Later Pods can invalidate an earlier result, even in the last allowed round.
    for pod, row in latest_rows.items():
        status = (runs.get(pod) or {}).get("status")
        if row["after"] == "completed" and status and status != "completed":
            row["after"] = status
    pending = [pod for pod in order if (runs.get(pod) or {}).get("status") == "needs_recalculation"
               or latest_rows.get(pod, {}).get("after") == "needs_recalculation"]
    newly_unblocked = [pod for pod, row in latest_rows.items() if pod not in completed and row["after"] == "completed" and pod not in pending]
    still_blocked = [pod for pod, row in latest_rows.items() if row["after"] == "blocked"]
    return {
        "schemaVersion": "realytics-reanalyze-on-evidence-v1",
        "triggered": True,
        "targets": [pod for pod in order if pod in attempted],
        "rows": rows,
        "rerunCount": len(rows),
        "reusedCount": sum(row.get("reused") is True for row in rows),
        "newlyUnblocked": newly_unblocked,
        "stillBlocked": still_blocked,
        "failedPods": [pod for pod, row in latest_rows.items() if row["after"] == "failed"],
        "pendingRecalculation": pending,
        "awaitingResult": [pod for pod, row in latest_rows.items() if row["after"] in {"awaiting_result", "running"}],
        "awaitingReview": [pod for pod, row in latest_rows.items() if row["after"] in {"awaiting_review", "pending_review"}],
        "cascadeComplete": not pending and bool(latest_rows) and all(row["after"] == "completed" for row in latest_rows.values()),
    }

"""Formal Chief lineage uses repository records instead of mutable projections."""
from copy import deepcopy

import pytest

from agent_platform import domain_agent_runtime, domain_pod_runtime
from agent_platform.runtime.repository import InMemoryAgentRunRepository
from schemas.orchestration import AgentPodPlan
from use_cases import chief_deal_orchestration as chief
from use_cases.chief_pod_records import pod_input_snapshot, stable_digest
from use_cases.chief_upstream_lineage import (
    CHIEF_UPSTREAM_BINDING_VERSION,
    PodUpstreamArtifactError,
    resolve_chief_upstream,
)


def _plan(key, dependencies=()):
    return AgentPodPlan(podKey=key, name=key, objective=key, dependencies=list(dependencies))


def _record(project_id, key, result, refs=None, calculation_ids=None):
    artifact_key = f"artifact:{key}"
    input_snapshot = {
        "dependencyArtifacts": refs or {},
        "upstreamBindingVersion": CHIEF_UPSTREAM_BINDING_VERSION,
    }
    row = {
        "projectId": project_id, "artifactKey": artifact_key, "podKey": key,
        "inputSnapshot": input_snapshot, "inputHash": stable_digest(input_snapshot),
        "result": result, "outputHash": stable_digest(result),
        "calculationRunIds": calculation_ids or [],
    }
    ref = {"status": "completed", "artifactKeys": [artifact_key], "outputHash": row["outputHash"],
           "calculationRunIds": row["calculationRunIds"]}
    return row, ref, {**ref, "inputHash": row["inputHash"]}


def _ledger():
    project_id = "scope-p"
    land = _plan("land_legal")
    market = _plan("market_product", [land.pod_key])
    feasibility = _plan("feasibility_cashflow", [market.pod_key])
    pf = _plan("pf_credit", [land.pod_key, feasibility.pod_key])
    plans = [land, market, feasibility, pf]
    land_artifact, land_ref, land_run = _record(project_id, land.pod_key, {"landAgentReview": {"status": "reviewed"}})
    market_artifact, market_ref, market_run = _record(
        project_id, market.pod_key, {"marketabilityAnalysis": {"grade": "B"}},
        {land.pod_key: land_ref},
    )
    cashflow = {"summary": {"totalRevenue": 1000, "totalProjectCost": 900},
                "riskFlags": [{"code": "EXACT_CASHFLOW_RUN", "severity": "medium"}]}
    req = {"requestType": "cash_flow_run_request_v1"}
    engine_run = {
        "projectId": project_id, "calculationRunId": "calc:cf", "engineKey": "cash_flow_engine", "status": "completed",
        "sourceLocator": {"sourceType": "chief_pod_artifact",
                          "artifactKey": "artifact:feasibility_cashflow", "podKey": "feasibility_cashflow",
                          "engineKey": "cash_flow_engine"},
        "inputSnapshot": req, "inputHash": stable_digest(req),
        "resultSnapshot": cashflow, "outputHash": stable_digest(cashflow),
    }
    feasibility_artifact, _, feasibility_run = _record(
        project_id, feasibility.pod_key,
        {"cashFlowRunResult": cashflow, "cashFlowRunRequest": req, "cashFlowBasisReview": {"status": "blocking"}},
        {market.pod_key: market_ref}, [engine_run["calculationRunId"]],
    )
    artifacts = {row["artifactKey"]: row for row in (land_artifact, market_artifact, feasibility_artifact)}
    pod_runs = {land.pod_key: land_run, market.pod_key: market_run, feasibility.pod_key: feasibility_run}
    return project_id, pf, plans, pod_runs, artifacts, {engine_run["calculationRunId"]: engine_run}


def test_resolves_transitive_market_and_exact_cashflow():
    project_id, pf, plans, runs, artifacts, calculations = _ledger()
    refs, output = resolve_chief_upstream(project_id, pf, plans, runs, artifacts.get, calculations.get)
    assert list(refs) == ["land_legal", "market_product", "feasibility_cashflow"]
    assert output["marketabilityAnalysis"]["grade"] == "B"
    assert output["cashFlowRunResult"] == calculations["calc:cf"]["resultSnapshot"]


def test_partial_feasibility_artifact_does_not_supply_unavailable_cashflow():
    project_id, pf, plans, runs, artifacts, _ = _ledger()
    key = "feasibility_cashflow"
    artifact, _, run = _record(
        project_id, key, {"cashFlowRunError": {"reason": "cash_flow_engine_input_not_ready"}},
        artifacts[f"artifact:{key}"]["inputSnapshot"]["dependencyArtifacts"],
    )
    artifacts[artifact["artifactKey"]] = artifact
    runs[key] = run
    _, output = resolve_chief_upstream(project_id, pf, plans, runs, artifacts.get, lambda _: None)
    assert output["cashFlowRunResult"] is None
    assert output["marketabilityAnalysis"]["grade"] == "B"


@pytest.mark.parametrize("cause, reason", [
    ("cross_project", "calculation_identity_mismatch"),
    ("different_artifact", "calculation_identity_mismatch"),
    ("changed_result", "calculation_identity_mismatch"),
    ("different_request", "calculation_input_mismatch"),
    ("missing", "calculation_missing"),
    ("new_market", "artifact_ancestry_changed"),
])
def test_rejects_wrong_run_or_changed_ancestor(cause, reason):
    project_id, pf, plans, runs, artifacts, calculations = _ledger()
    calc = calculations["calc:cf"]
    if cause == "cross_project":
        calc["projectId"] = "other"
    elif cause == "different_artifact":
        calc["sourceLocator"]["artifactKey"] = "artifact:older"
    elif cause == "changed_result":
        calc["resultSnapshot"] = {"summary": {"totalRevenue": 7}}
        calc["outputHash"] = stable_digest(calc["resultSnapshot"])
    elif cause == "different_request":
        calc["inputSnapshot"] = {"requestType": "cash_flow_run_request_v1", "monthlyPolicy": "different"}
        calc["inputHash"] = stable_digest(calc["inputSnapshot"])
    elif cause == "missing":
        del calculations["calc:cf"]
    elif cause == "new_market":
        artifact = artifacts.pop("artifact:market_product")
        artifact["artifactKey"] = "artifact:market_product:new"
        artifacts[artifact["artifactKey"]] = artifact
        runs["market_product"]["artifactKeys"] = [artifact["artifactKey"]]
    with pytest.raises(PodUpstreamArtifactError) as caught:
        resolve_chief_upstream(project_id, pf, plans, runs, artifacts.get, calculations.get)
    assert caught.value.pod_key == "pf_credit"
    assert caught.value.dependency_pod_key == "feasibility_cashflow"
    assert caught.value.reason == reason


def test_pf_consumes_bound_sources_without_publishing_over_old_projection(monkeypatch):
    project_id, _, plans, runs, artifacts, calculations = _ledger()
    # MOCK-DATA: use a fixed graph with isolated in-memory record persistence.
    monkeypatch.setattr(chief, "_agent_pods", lambda *_: plans)
    monkeypatch.setattr(chief, "_load_pod_ai_review_findings", lambda _: {})
    monkeypatch.setattr(chief, "run_pod_ai_review_with_contract", lambda **_: {})
    monkeypatch.setattr(domain_agent_runtime, "StorageAgentRunRepository", lambda: child_runtime)
    monkeypatch.setattr(domain_pod_runtime, "StorageAgentRunRepository", lambda: pod_runtime)
    child_runtime = InMemoryAgentRunRepository()
    pod_runtime = InMemoryAgentRunRepository()
    stale = {"riskFlags": [{"code": "OLD_MUTABLE_PROJECTION", "severity": "high"}]}
    project = {
        "project": {"id": project_id, "name": "Lineage verification"},
        "land": {"pnu": "1111010100100010000", "officialLandPricePerSqm": 1000},
        "source_documents": [{"documentType": "business_plan", "archiveId": "test"}],
        "feasibility_input": {"total_revenue": 1000, "total_cost": 900},
        "pf_structure": [{"tranche": "Senior", "amount": 500, "priority": 1}],
        "cashFlowRunResult": deepcopy(stale),
        "chief_orchestration_state": {"podRuns": runs},
    }

    upstream = artifacts["artifact:feasibility_cashflow"]
    snapshot = pod_input_snapshot("feasibility_cashflow", project)
    snapshot.update(upstream["inputSnapshot"])
    upstream["inputSnapshot"] = snapshot
    upstream["inputHash"] = stable_digest(snapshot)
    runs["feasibility_cashflow"]["inputHash"] = upstream["inputHash"]

    def save_artifact(record):
        artifacts[record["artifactKey"]] = deepcopy(record)
        return record

    plan = chief.run_chief_deal_pod_use_case(
        project_id, "pf_credit", project, {},
        artifact_sink=save_artifact, upstream_artifact_loader=artifacts.get,
        upstream_calculation_loader=calculations.get,
    )
    pf = next(row for row in plan["podRuns"] if row["podKey"] == "pf_credit")
    assert pf["attempted"] is True
    saved = artifacts[pf["artifactKeys"][0]]
    assert saved["inputSnapshot"]["cashFlowRunResult"] == calculations["calc:cf"]["resultSnapshot"]
    codes = {row["code"] for row in saved["result"]["riskRegister"]["risks"]}
    assert {"EXACT_CASHFLOW_RUN", "CASH_FLOW_BASIS_RECONCILIATION"} <= codes
    assert "OLD_MUTABLE_PROJECTION" not in codes
    assert project["cashFlowRunResult"] == stale
    request_metadata = pod_runtime.get_run(saved["domainAgentRuntime"]["agentRunId"]).request_summary
    assert set(request_metadata["upstreamResultIds"]) == {
        "artifact:land_legal", "artifact:market_product", "artifact:feasibility_cashflow", "calc:cf",
    }

    project["feasibility_input"]["total_cost"] = 800
    before = deepcopy(project)
    with pytest.raises(PodUpstreamArtifactError) as caught:
        chief.run_chief_deal_pod_use_case(
            project_id, "pf_credit", project, {},
            upstream_artifact_loader=artifacts.get, upstream_calculation_loader=calculations.get,
        )
    assert caught.value.dependency_pod_key == "feasibility_cashflow"
    assert caught.value.reason == "upstream_business_inputs_changed"
    assert project == before

    project["feasibility_input"]["total_cost"] = 900
    before = deepcopy(project)
    with pytest.raises(PodUpstreamArtifactError) as caught:
        chief.run_chief_deal_pod_use_case(
            project_id, "pf_credit", project, {"total_cost": 800},
            upstream_artifact_loader=artifacts.get, upstream_calculation_loader=calculations.get,
        )
    assert caught.value.reason == "upstream_business_inputs_changed"
    assert project == before

    calculations["calc:cf"]["sourceLocator"]["artifactKey"] = "artifact:stale"
    with pytest.raises(PodUpstreamArtifactError):
        chief.run_chief_deal_pod_use_case(
            project_id, "pf_credit", project, {},
            upstream_artifact_loader=artifacts.get, upstream_calculation_loader=calculations.get,
        )
    assert project == before


def test_new_artifact_with_equal_result_marks_transitive_dependents_stale(monkeypatch):
    project_id, _, _, _, _, _ = _ledger()
    land = _plan("land_legal")
    cost = _plan("cost_schedule", ["land_legal"])
    feasibility = _plan("feasibility_cashflow", ["cost_schedule"])
    pf = _plan("pf_credit", ["feasibility_cashflow"])
    plans = [land, cost, feasibility, pf]
    land_record, _, land_run = _record(project_id, "land_legal", {})
    artifacts = {land_record["artifactKey"]: land_record}
    running = InMemoryAgentRunRepository()
    monkeypatch.setattr(chief, "_agent_pods", lambda *_: plans)
    monkeypatch.setattr(chief, "_load_pod_ai_review_findings", lambda _: {})
    monkeypatch.setattr(chief, "run_pod_ai_review_with_contract", lambda **_: {})
    monkeypatch.setattr(domain_pod_runtime, "StorageAgentRunRepository", lambda: running)
    monkeypatch.setattr(chief, "_execute_pod_artifact", lambda *_: {
        "artifactType": "cost_schedule_pod_result", "costBreakdown": {"totalCost": 800},
    })
    project = {
        "project": {"id": project_id, "name": "Repeatable output"},
        "land": {"pnu": "1111010100100010000", "officialLandPricePerSqm": 1000},
        "source_documents": [{"documentType": "business_plan", "archiveId": "test"}],
        "feasibility_input": {"total_cost": 800},
        "chief_orchestration_state": {"podRuns": {"land_legal": land_run}},
    }

    def save(row):
        artifacts[row["artifactKey"]] = deepcopy(row)
        return row

    def execute():
        return chief.run_chief_deal_pod_use_case(
            project_id, "cost_schedule", project, {}, artifact_sink=save,
            upstream_artifact_loader=artifacts.get, upstream_calculation_loader=lambda _: None,
        )

    first = execute()
    first_key = next(row["artifactKeys"][0] for row in first["podRuns"] if row["podKey"] == "cost_schedule")
    assert execute()["reusedPodArtifact"] == first_key
    project["feasibility_input"]["total_cost"] = 900
    new = execute()
    runs = {row["podKey"]: row for row in new["podRuns"]}
    new_key = runs["cost_schedule"]["artifactKeys"][0]
    assert new_key != first_key
    assert artifacts[new_key]["outputHash"] == artifacts[first_key]["outputHash"]
    assert runs["feasibility_cashflow"]["status"] == runs["pf_credit"]["status"] == "needs_recalculation"
    events = runs["pf_credit"]["recalculationEvents"]
    assert events[-1]["trigger"] == "cost_schedule_lineage_rebound"
    assert events[-1]["sourceArtifactKey"] == new_key

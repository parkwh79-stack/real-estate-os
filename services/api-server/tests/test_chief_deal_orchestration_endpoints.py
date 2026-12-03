import copy
import json

import pytest
from fastapi.testclient import TestClient
from main import app
from routers.projects import ORCHESTRATIONS_DB, PROJECTS_DB
from storage import (
    get_project_record,
    upsert_calculation_run_record,
    upsert_chief_pod_artifact_record,
    upsert_land_evidence_record,
    upsert_orchestration_run,
    upsert_project_record,
)
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.chief_pod_records import stable_digest
from use_cases.chief_upstream_lineage import CHIEF_UPSTREAM_BINDING_VERSION
from use_cases.report_calculation_basis import calculation_issue


@pytest.fixture(autouse=True)
def _isolated_chief_e2e_database(tmp_path, monkeypatch):
    """Keep endpoint tests off developer/pilot state and the default runtime DB."""
    original_projects = copy.deepcopy(PROJECTS_DB)
    original_orchestrations = copy.deepcopy(ORCHESTRATIONS_DB)
    monkeypatch.setenv("REALYTICS_STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("REALYTICS_SQLITE_FILE", str(tmp_path / "chief-e2e.sqlite3"))
    monkeypatch.setenv("REALYTICS_AI_PROVIDER", "none")
    import use_cases.legal_pod as legal_pod

    monkeypatch.setattr(
        legal_pod,
        "run_korean_law_mcp",
        lambda project_data: {
            "source": "test-law-context",
            "connected": True,
            "references": [
                {
                    "lawName": "National Land Planning Act",
                    "article": "Article 36",
                    "sourceUrl": "https://example.invalid/law/article-36",
                }
            ],
        },
    )
    PROJECTS_DB.clear()
    ORCHESTRATIONS_DB.clear()
    project_id = "chief-e2e-project"
    project_data = {"project": {"id": project_id, "name": "Chief isolated E2E project"}}
    PROJECTS_DB[project_id] = project_data
    upsert_project_record(project_id, project_data)
    yield
    PROJECTS_DB.clear()
    PROJECTS_DB.update(original_projects)
    ORCHESTRATIONS_DB.clear()
    ORCHESTRATIONS_DB.update(original_orchestrations)


def first_project_id(client: TestClient) -> str:
    return client.get("/projects/").json()[0]["project"]["id"]


def _cost_schedule_project(client):
    project_id = first_project_id(client)
    data = PROJECTS_DB[project_id]
    data.update({
        "source_documents": [{"documentType": "business_plan", "originalFileName": "cost-review.xlsx"}],
        "feasibility_input": {"total_revenue": 1000, "total_cost": 800,
                              "construction_cost": 500, "land_cost": 200, "finance_cost": 50, "other_cost": 50},
        "schedule": {"construction_start": "M0", "completion": "M2"},
    })
    # MOCK-DATA: Land-Legal engine execution itself is covered by the full graph test.
    snapshot = {"dependencyArtifacts": {}, "upstreamBindingVersion": CHIEF_UPSTREAM_BINDING_VERSION}
    result = {"artifactType": "land_legal_pod_result"}
    key = "artifact:land_legal:cost-test"
    lineage = {"inputHash": stable_digest(snapshot), "outputHash": stable_digest(result), "calculationRunIds": []}
    data["chief_orchestration_state"] = {"podRuns": {"land_legal": {
        **lineage, "status": "completed", "artifactKeys": [key],
    }}}
    upsert_project_record(project_id, data)
    upsert_chief_pod_artifact_record(project_id, {
        **lineage, "artifactKey": key, "podKey": "land_legal", "inputSnapshot": snapshot, "result": result,
    })
    return project_id


def test_failed_queued_work_is_persisted_without_uncommitted_domain_outputs(monkeypatch):
    from storage import get_project_record
    import use_cases.chief_deal_orchestration as chief
    client = TestClient(app)
    project_id = _cost_schedule_project(client)
    data = PROJECTS_DB[project_id]
    data["chief_orchestration_state"]["workOrders"] = [
        {"workOrderId": "queued-work", "podKey": "cost_schedule", "action": "rerun_pod", "status": "queued"}]
    upsert_project_record(project_id, data)
    def fail(**kwargs):
        kwargs["project_data"]["uncommitted_result"] = 999
        raise RuntimeError("controlled execution failure")
    monkeypatch.setattr(chief, "run_domain_pod_with_contract", fail)
    response = client.post(f"/projects/{project_id}/chief-orchestration/run-pod", json={"podKey": "cost_schedule"})
    assert response.status_code == 502
    saved = get_project_record(project_id)
    assert saved["chief_orchestration_state"]["workOrders"][0]["status"] == "failed"
    assert "uncommitted_result" not in saved


def _run_cost_schedule(client, project_id):
    response = client.post(f"/projects/{project_id}/chief-orchestration/run-pod", json={
        "podKey": "cost_schedule", "options": {"podAiReviewMode": "deterministic"},
    })
    assert response.status_code == 200, response.text
    run = next(row for row in response.json()["podRuns"] if row["podKey"] == "cost_schedule")
    artifact = client.get(f"/projects/{project_id}/chief-orchestration/artifacts/{run['artifactKeys'][0]}")
    assert artifact.status_code == 200
    return artifact.json()


def test_cost_schedule_reexecution_publishes_latest_derived_project_value_and_cached_result():
    client = TestClient(app)
    project_id = _cost_schedule_project(client)
    first = _run_cost_schedule(client, project_id)
    original_projection = client.get(f"/projects/{project_id}").json()["costSchedule"]
    assert original_projection == first["result"]
    assert original_projection["costBreakdown"]["totalCost"] == 800

    updated = client.put(f"/projects/{project_id}", json={
        "feasibility_input": {"total_cost": 900, "construction_cost": 600},
    })
    assert updated.status_code == 200
    second = _run_cost_schedule(client, project_id)
    current = client.get(f"/projects/{project_id}").json()["costSchedule"]
    assert second["result"]["costBreakdown"]["totalCost"] == 900
    assert current == second["result"]
    assert current["costBreakdown"]["totalCost"] == 900

    # Reopening an older, still hash-bound derived projection must also be
    # repaired when the latest successful deterministic Pod run is replayed.
    PROJECTS_DB[project_id]["costSchedule"] = copy.deepcopy(original_projection)
    upsert_project_record(project_id, PROJECTS_DB[project_id])
    replay = _run_cost_schedule(client, project_id)
    assert replay["domainAgentRuntime"]["replayed"] is True
    assert replay["artifactKey"] == second["artifactKey"]
    assert client.get(f"/projects/{project_id}").json()["costSchedule"] == replay["result"]

    # A manual edit retaining the historical artifactType is still user input:
    # its content no longer matches a stored Chief artifact hash.
    manual = client.put(f"/projects/{project_id}", json={"costSchedule": {"costBreakdown": {"totalCost": 123}}})
    assert manual.status_code == 200
    preserved = manual.json()["costSchedule"]
    rerun = _run_cost_schedule(client, project_id)
    assert rerun["result"]["costBreakdown"]["totalCost"] == 900
    assert client.get(f"/projects/{project_id}").json()["costSchedule"] == preserved


@pytest.mark.parametrize("provided", [
    {"rows": [{"monthIndex": 0, "constructionCost": 123}], "sourceType": "manual_input"},
    {"rows": [{"monthIndex": 0, "constructionCost": 123}], "approvalStatus": "approved",
     "approval": {"approvedInputSnapshotId": "existing-approved-input"}},
    {"artifactType": "cost_schedule_pod_result", "costBreakdown": {"totalCost": 123}},
    None,
])
def test_cost_schedule_keeps_unprovenanced_or_explicit_project_input(provided):
    client = TestClient(app)
    project_id = _cost_schedule_project(client)
    supplied = client.put(f"/projects/{project_id}", json={"costSchedule": provided})
    assert supplied.status_code == 200
    result = _run_cost_schedule(client, project_id)
    assert result["result"]["costBreakdown"]["totalCost"] == 800
    assert client.get(f"/projects/{project_id}").json()["costSchedule"] == provided


def test_cost_schedule_pod_and_child_cache_share_consumed_cost_assumptions(monkeypatch):
    import use_cases.chief_deal_orchestration as chief

    client = TestClient(app)
    project_id = _cost_schedule_project(client)
    data = PROJECTS_DB[project_id]
    data["feasibility_input"].pop("construction_cost")
    data["feasibility_input"].pop("total_cost")
    data["architectural_plan"] = {"gross_floor_area_sqm": 100}
    data["cost_assumptions"] = {"construction_cost_per_sqm": 5}
    upsert_project_record(project_id, data)
    pod_inputs, child_inputs = [], []
    pod_runtime = chief.run_domain_pod_with_contract
    child_runtime = chief.run_domain_agent_callable_with_contract

    def traced_pod(**kwargs):
        pod_inputs.append(copy.deepcopy(kwargs["input_snapshot"]))
        return pod_runtime(**kwargs)

    def traced_child(**kwargs):
        child_inputs.append(copy.deepcopy(kwargs["input_snapshot"]))
        return child_runtime(**kwargs)

    monkeypatch.setattr(chief, "run_domain_pod_with_contract", traced_pod)
    monkeypatch.setattr(chief, "run_domain_agent_callable_with_contract", traced_child)
    first = _run_cost_schedule(client, project_id)
    assert first["result"]["costBreakdown"]["constructionCost"] == 500
    assert first["result"]["costBreakdown"]["totalCost"] == 800
    unchanged_feasibility = copy.deepcopy(PROJECTS_DB[project_id]["feasibility_input"])
    updated = client.put(f"/projects/{project_id}", json={"cost_assumptions": {"construction_cost_per_sqm": 6}})
    assert updated.status_code == 200
    assert updated.json()["feasibility_input"] == unchanged_feasibility
    second = _run_cost_schedule(client, project_id)
    assert second["domainAgentRuntime"]["replayed"] is False
    assert second["result"]["costBreakdown"]["constructionCost"] == 600
    assert second["result"]["costBreakdown"]["totalCost"] == 900
    assert first["domainAgentRuntime"]["agentRunId"] != second["domainAgentRuntime"]["agentRunId"]
    assert first["result"]["agentRuntimeExecutions"][0]["agentRunId"] != second["result"]["agentRuntimeExecutions"][0]["agentRunId"]
    assert second["result"]["agentRuntimeExecutions"][0]["replayed"] is False
    assert len(child_inputs) == 2
    assert child_inputs == [row["developmentFeasibilityInput"] for row in pod_inputs]

    replay = _run_cost_schedule(client, project_id)
    assert replay["domainAgentRuntime"]["replayed"] is True
    assert replay["domainAgentRuntime"]["agentRunId"] == second["domainAgentRuntime"]["agentRunId"]
    assert len(child_inputs) == 2
    assert pod_inputs[-1]["developmentFeasibilityInput"] == child_inputs[-1]
    assert client.get(f"/projects/{project_id}").json()["costSchedule"] == replay["result"]


def test_saved_cash_flow_does_not_bypass_pf_prerequisites(monkeypatch):
    from use_cases import chief_pod_auto_supplement

    client = TestClient(app)
    project_id = first_project_id(client)
    project = PROJECTS_DB[project_id]
    project.update({
        "source_documents": [{"documentType": "business_plan", "originalFileName": "test-plan.pdf"}],
        "landLedger": {"sourceName": "test-parcel-list.xlsx", "parcels": []},
    })
    upsert_project_record(project_id, project)
    upsert_calculation_run_record(project_id, {
        "calculationRunId": "standalone-workbook-cash-flow",
        "engineKey": "cash_flow_engine",
        "status": "completed",
        "inputSnapshot": {"currency": "KRW"},
        "resultSnapshot": {
            "analysisType": "realytics_cash_flow_engine_v1",
            "status": "completed",
            "analysisOnly": True,
            "sourceBasis": "captured_workbook_cash_flow",
            "reportEligible": False,
            "periodBasis": {
                "schemaVersion": "cash-flow-period-basis-v1",
                "kind": "calendar_monthly",
                "calendarStart": "2025-03",
            },
            "monthlyCashFlow": [{"monthIndex": 0}, {"monthIndex": 1}],
            "summary": {"totalRevenue": 100, "totalProjectCost": 90, "totalPfDraw": 20, "endingCash": 10},
        },
    })
    workspace = client.get(f"/projects/{project_id}/workspace/context?page=pf&track=pf")
    assert workspace.status_code == 200, workspace.text
    page = workspace.json()["pageData"]
    readiness = page["pfCreditReadiness"]
    assert readiness["ready"] is False
    assert page["latestPfCreditArtifact"] == {}
    assert readiness["cashFlowReference"] == {
        "calculationRunId": "standalone-workbook-cash-flow",
        "calendarStart": "2025-03", "periodCount": 2, "sourceBasis": "captured_workbook_cash_flow",
        "analysisOnly": True, "binding": "independent",
    }
    assert {item["itemId"] for item in readiness["missingInputs"]} >= {
        "pnu_or_land_ledger_missing", "land_evidence_missing", "pf_structure_missing",
    }
    stored_before = get_project_record(project_id)
    response = client.post(f"/projects/{project_id}/chief-orchestration/run-pod", json={
        "podKey": "pf_credit", "workflowTrack": "pf",
    })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "pod_dependencies_incomplete"
    assert detail["dependencies"] == readiness["dependencies"]
    assert [(dep["podKey"], dep["status"]) for dep in detail["dependencies"]] == [
        ("land_legal", "not_run"), ("market_product", "not_run"), ("feasibility_cashflow", "not_run"),
    ]
    assert get_project_record(project_id) == stored_before

    project["chief_orchestration_state"]["podRuns"] = {
        dep["podKey"]: {"status": "completed"} for dep in detail["dependencies"]
    }
    project["land"] = {"pnu": "1111010100100010000"}
    upsert_project_record(project_id, project)
    upsert_land_evidence_record(project_id, {
        "evidenceType": "pnu_resolution", "pnu": "1111010100100010000",
    })
    upsert_land_evidence_record(project_id, {
        "evidenceType": "official_land_price", "pnu": "1111010100100020000", "pricePerSqm": 1_000_000,
    })
    monkeypatch.setattr(chief_pod_auto_supplement, "auto_supplement_pod_inputs", lambda *_: [])
    response = client.post(f"/projects/{project_id}/chief-orchestration/run-pod", json={
        "podKey": "pf_credit", "workflowTrack": "pf",
        "options": {"_storedChiefLandEvidence": {"records": [{"evidenceType": "official_land_price"}]}},
    })
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "pod_inputs_missing"
    assert [item["itemId"] for item in detail["missingInputs"]] == ["land_evidence_missing"]
    assert client.get(f"/projects/{project_id}/chief-orchestration/artifacts").json()["records"] == []


def test_chief_orchestration_endpoints():
    client = TestClient(app)
    project_id = first_project_id(client)

    # Unblock land_legal by updating the project record in the db
    project_data = PROJECTS_DB[project_id]
    project_data["source_documents"] = [{"documentType": "business_plan", "originalFileName": "business.pdf", "archiveId": "a1"}]
    project_data["land"] = {"pnu": "1111010100100010000"}
    project_data["regulation"] = {"zoning": "residential", "far": 300, "bcr": 60}
    project_data["legal"] = {"permitStatus": "pending"}
    project_data["market"] = {
        "manualComparables": [{"name": "Comparable A", "pricePerPy": 30_000_000}]
    }
    project_data["product_mix"] = [
        {
            "type": "apartment",
            "units": 100,
            "avgUnitPrice": 1_000_000_000,
            "totalRevenue": 100_000_000_000,
        }
    ]
    project_data["feasibility_input"] = {
        "total_revenue": 100_000_000_000,
        "total_cost": 80_000_000_000,
        "construction_cost": 30_000_000_000,
        "land_cost": 50_000_000_000,
    }
    project_data["schedule"] = {"construction_start": "2026-01", "completion": "2029-01"}
    project_data["pf_structure"] = [
        {"tranche": "Senior", "amount": 50_000_000_000, "priority": 1}
    ]
    upsert_project_record(project_id, project_data)

    # MOCK-DATA: Keep scoped land evidence in the ledger, as in hosted mode.
    land_record = upsert_land_evidence_record(project_id, {
        "evidenceType": "official_land_price",
        "pnu": "1111010100100010000",
        "pricePerSqm": 1_000_000,
        "sourceLocator": {"type": "public_record", "row": 1},
        "verificationStatus": "verified",
    })
    # 1. Get Plan
    res = client.post(
        f"/projects/{project_id}/chief-orchestration/plan",
        json={"analysisPurpose": "unit_test_plan", "workflowTrack": "pf"}
    )
    assert res.status_code == 200
    plan = res.json()
    assert plan["schemaVersion"] == "realytics-chief-deal-orchestration-v1"
    assert len(plan["agentPods"]) == 6
    assert plan["analysisPurpose"] == "unit_test_plan"
    assert plan["taskGraph"]["workflowTrack"] == "pf"
    assert ("market_product", "pf_credit") in {
        (edge["from"], edge["to"]) for edge in plan["taskGraph"]["edges"]
    }

    # 2. Run Pod (e.g. land_legal with trigger)
    res_run = client.post(
        f"/projects/{project_id}/chief-orchestration/run-pod",
        json={
            "podKey": "land_legal",
            "workflowTrack": "pf",
            "options": {"forceTrigger": "legal_product_infeasible", "podAiReviewMode": "deterministic"}
        }
    )
    assert res_run.status_code == 200
    plan_updated = res_run.json()
    
    runs = {run["podKey"]: run for run in plan_updated["podRuns"]}
    assert runs["land_legal"]["status"] == "completed"
    assert runs["land_legal"]["artifactKeys"]
    assert runs["market_product"]["status"] == "needs_recalculation"
    assert runs["feasibility_cashflow"]["status"] == "needs_recalculation"
    assert runs["pf_credit"]["status"] == "needs_recalculation"

    artifacts_res = client.get(f"/projects/{project_id}/chief-orchestration/artifacts?pod_key=land_legal")
    assert artifacts_res.status_code == 200
    artifacts = artifacts_res.json()["records"]
    assert artifacts
    assert artifacts[0]["podKey"] == "land_legal"
    assert artifacts[0]["result"]["artifactType"] == "land_legal_pod_result"
    assert "legalPermitReview" in artifacts[0]["result"]
    assert artifacts[0]["podAiReviewId"]

    reviews_res = client.get(f"/projects/{project_id}/chief-orchestration/pod-ai-reviews?pod_key=land_legal")
    assert reviews_res.status_code == 200
    reviews = reviews_res.json()["records"]
    assert reviews
    assert reviews[0]["podKey"] == "land_legal"
    assert reviews[0]["sourceArtifactKey"] == artifacts[0]["artifactKey"]
    assert (reviews[0].get("aiBrainUsed") or {}).get("selection_source")

    review_res = client.get(f"/projects/{project_id}/chief-orchestration/pod-ai-reviews/{reviews[0]['reviewId']}")
    assert review_res.status_code == 200
    assert review_res.json()["agentId"] == "LandLegalPodAIReviewer"

    durable = reviews[0]["agentPlatform"]["durableRuntime"]
    agent_run_id = durable["agentRunId"]
    assert durable["status"] in {"completed", "completed_with_review", "blocked"}
    agent_runs_res = client.get(f"/projects/{project_id}/chief-orchestration/agent-runs")
    assert agent_runs_res.status_code == 200
    assert any(item["runId"] == agent_run_id for item in agent_runs_res.json()["records"])
    agent_run_res = client.get(f"/projects/{project_id}/chief-orchestration/agent-runs/{agent_run_id}")
    assert agent_run_res.status_code == 200
    assert agent_run_res.json()["run"]["runId"] == agent_run_id
    assert agent_run_res.json()["steps"]
    assert all("api_key" not in json.dumps(item) for item in agent_run_res.json()["brainUsageEvents"])

    handoff_res = client.get(f"/projects/{project_id}/chief-orchestration/handoffs?from_agent=land_legal")
    assert handoff_res.status_code == 200
    handoffs = handoff_res.json()["records"]
    assert handoffs
    assert handoffs[0]["payload"]["sourceArtifactKey"] == artifacts[0]["artifactKey"]

    events_res = client.get(f"/projects/{project_id}/chief-orchestration/recalculation-events?source_pod=land_legal")
    assert events_res.status_code == 200
    events = events_res.json()["records"]
    assert events
    assert events[0]["trigger"] == "legal_product_infeasible"
    assert "pf_credit" in events[0]["targetPods"]

    artifact_key = artifacts[0]["artifactKey"]
    artifact_res = client.get(f"/projects/{project_id}/chief-orchestration/artifacts/{artifact_key}")
    assert artifact_res.status_code == 200
    assert artifact_res.json()["artifactKey"] == artifact_key
    
    # 3. Check that the recalculation event is persisted (we can fetch plan again)
    res_fetch = client.post(
        f"/projects/{project_id}/chief-orchestration/plan",
        json={"analysisPurpose": "unit_test_plan", "workflowTrack": "pf"}
    )
    assert res_fetch.status_code == 200
    plan_fetched = res_fetch.json()
    runs_fetched = {run["podKey"]: run for run in plan_fetched["podRuns"]}
    assert runs_fetched["land_legal"]["status"] == "completed"
    assert runs_fetched["market_product"]["status"] == "needs_recalculation"

    res_all = client.post(
        f"/projects/{project_id}/chief-orchestration/run-all-pods",
        json={"workflowTrack": "pf", "options": {"podAiReviewMode": "deterministic"}},
    )
    assert res_all.status_code == 200
    all_body = res_all.json()
    assert all_body["runAllSummary"]["requestedPodCount"] == 6
    assert all_body["runAllSummary"]["completedCount"] >= 1
    assert "rows" in all_body["runAllSummary"]

    calculations_res = client.get(f"/projects/{project_id}/calculation-runs")
    assert calculations_res.status_code == 200
    calculation_rows = calculations_res.json()["records"]
    engine_keys = {row["engineKey"] for row in calculation_rows}
    assert "development_feasibility" in engine_keys
    assert "cash_flow_engine" in engine_keys
    cash_flow_run = next(row for row in calculation_rows if row["engineKey"] == "cash_flow_engine")
    executed_request = {key: value for key, value in cash_flow_run["inputSnapshot"].items() if key != "financialInputHash"}
    assert executed_request["requestType"] == "cash_flow_run_request_v1"
    assert cash_flow_run["financialInputHash"] == financial_input_hash(executed_request)
    assert cash_flow_run["inputSnapshot"]["financialInputHash"] == cash_flow_run["financialInputHash"]
    parent_artifact = client.get(
        f"/projects/{project_id}/chief-orchestration/artifacts/{cash_flow_run['sourceLocator']['artifactKey']}"
    ).json()
    assert parent_artifact["result"]["cashFlowRunRequest"] == executed_request
    assert parent_artifact["domainAgentRuntime"]["agentRunId"] == cash_flow_run["sourceLocator"]["agentRunId"]

    pf_workspace = client.get(f"/projects/{project_id}/workspace/context?page=pf&track=pf")
    assert pf_workspace.status_code == 200, pf_workspace.text
    page = pf_workspace.json()["pageData"]
    pf_ref = page["latestPfCreditArtifact"]
    pf_artifact = next(row for row in page["chiefArtifacts"] if row["artifactKey"] == pf_ref["artifactKey"])
    assert {"pfStructure", "riskRegister", "creditReviewDecision", "covenantEod"} <= set(pf_artifact["result"])
    upstream = pf_artifact["inputSnapshot"]["dependencyArtifacts"]
    assert upstream.keys() == {"land_legal", "market_product", "feasibility_cashflow"}
    assert all(row["artifactKeys"] for row in upstream.values())
    assert upstream["feasibility_cashflow"]["calculationRunIds"]
    pf_calculation = next(
        row for row in calculation_rows
        if row["engineKey"] == "pf_structure" and row["calculationRunId"] in pf_artifact["calculationRunIds"]
    )
    assert pf_calculation["sourceLocator"]["artifactKey"] == pf_artifact["artifactKey"]
    assert calculation_issue(pf_calculation, "pf") is None
    assert land_record["evidenceId"] in {
        row["evidenceId"] for row in pf_artifact["inputSnapshot"]["landEvidence"]["records"]
    }
    assert "landEvidence" not in PROJECTS_DB[project_id]

    cure_res = client.post(
        f"/projects/{project_id}/chief-orchestration/unsold-ltv-cure",
        json={
            "cureType": "additional_collateral",
            "amount": 1000000,
            "evidence": {
                "evidenceId": "test-collateral-evidence-001",
                "sourceType": "manual_upload",
                "note": "Test evidence locator",
            },
        },
    )
    assert cure_res.status_code == 200
    cure_body = cure_res.json()
    assert cure_body["cure"]["status"] == "active"
    assert cure_body["cure"]["evidenceIds"] == ["test-collateral-evidence-001"]
    assert "approvalReadinessGate" in cure_body
    assert cure_body["run"]["projectId"] == project_id


def test_recent_work_returns_resume_action_and_continuation_match():
    client = TestClient(app)
    project_id = first_project_id(client)
    project_data = PROJECTS_DB[project_id]
    project_data["source_documents"] = [{
        "documentType": "business_plan",
        "originalFileName": "repeatable-plan.pdf",
        "sha256": "sha-repeatable-001",
    }]
    project_data["chief_orchestration_state"] = {
        "approvalReadinessGate": {"status": "not_ready_for_approval"}
    }
    upsert_project_record(project_id, project_data)
    # MOCK-DATA: resuming a review requires an existing analysis in this
    # isolated database; a readiness flag alone is not evidence of a prior run.
    upsert_orchestration_run(project_id, "resume-review-run", {
        "run_id": "resume-review-run",
        "project_id": project_id,
        "workflow": "full_pf_review",
        "status": "completed_with_warnings",
        "executionStatus": "completed_with_warnings",
        "approvalStatus": "not_requested",
        "steps": [],
        "errors": [],
        "started_at": "2026-09-15T00:00:00+00:00",
        "completed_at": "2026-09-15T00:01:00+00:00",
    })

    recent = client.get("/projects/recent-work")
    assert recent.status_code == 200
    body = recent.json()
    assert body["schemaVersion"] == "realytics-recent-work-v2"
    item = next(row for row in body["items"] if row["projectId"] == project_id)
    assert item["nextAction"] == "resume_open_reviews"
    assert item["latestRunId"] == "resume-review-run"
    assert item["approvalReadinessStatus"] == "not_ready_for_approval"
    assert item["approvalStatus"] != item["approvalReadinessStatus"]
    assert "sha-repeatable-001" in item["sourceHashes"]

    check = client.post("/projects/intake/continuation-check", json={"files": [{"name": "repeatable-plan.pdf", "sha256": "sha-repeatable-001"}]})
    assert check.status_code == 200
    match = next(row for row in check.json()["matches"] if row["projectId"] == project_id)
    assert match["nextAction"] == "resume_existing_review"
    assert match["matchedFiles"][0]["matchedDocument"]["originalFileName"] == "repeatable-plan.pdf"


def test_workspace_context_persists_shared_deal_state_and_page_data():
    client = TestClient(app)
    project_id = first_project_id(client)
    project_data = PROJECTS_DB[project_id]
    project_data["source_documents"] = [
        {"documentType": "business_plan", "originalFileName": "business.pdf", "archiveId": "ctx-a1"}
    ]
    project_data["landLedger"] = {
        "parcels": [
            {"sequence": 1, "addressFragment": "대구 달서구 본동 123-4", "normalizedLotNumber": "123-4"}
        ]
    }
    upsert_project_record(project_id, project_data)

    res = client.get(f"/projects/{project_id}/workspace/context?page=input_package&track=pf")
    assert res.status_code == 200
    body = res.json()
    assert body["schemaVersion"] == "realytics-workspace-page-context-v1"
    assert body["projectMemory"]["projectId"] == project_id
    assert body["pageData"]["sourceDocumentSummary"]["count"] >= 1
    assert body["pageData"]["landLedgerSummary"]["parcelCount"] >= 1
    assert body["pageDataContract"]["page"] == "input_package"
    assert set(body["pageDataContract"]["requiredPageDataFields"]).issubset(body["pageData"].keys())
    assert body["dealStateGraph"]["schemaVersion"] == "realytics-shared-deal-state-graph-record-v1"
    assert PROJECTS_DB[project_id]["chief_orchestration_state"]["sharedDealStateGraph"]["projectId"] == project_id


def test_document_review_workspace_is_one_versioned_server_read_model():
    client = TestClient(app)
    project_id = first_project_id(client)
    project_data = PROJECTS_DB[project_id]
    project_data["source_documents"] = [
        {
            "documentType": "business_plan",
            "originalFileName": "business.pdf",
            "archiveId": "a" * 64,
            "originalFileHash": "a" * 64,
            "sha256": "a" * 64,
            "uploadedAt": "2026-07-27T01:00:00+00:00",
        }
    ]
    upsert_project_record(project_id, project_data)

    response = client.get(f"/projects/{project_id}/workspace/document-review")

    assert response.status_code == 200
    body = response.json()
    assert body["schemaVersion"] == "realytics-document-review-workspace-v1"
    assert body["viewModelVersion"] == "document-review-workspace-2026-07-27"
    assert body["projectId"] == project_id
    assert body["snapshotId"].startswith(f"document-review:{project_id}:")
    assert len(body["snapshotHash"]) == 64
    assert body["sourceDocuments"][0]["originalFileName"] == "business.pdf"
    assert body["reviewQueue"] == []
    assert body["snapshotDiffs"] == []
    assert body["authority"] == {
        "candidateOnly": True,
        "authoritativeProjectionMutated": False,
        "approvalAuthority": "approved_input_snapshot_only",
        "assembly": "server_versioned_read_model",
    }


def test_workspace_context_page_data_contracts_for_core_pages():
    client = TestClient(app)
    project_id = first_project_id(client)
    project_data = PROJECTS_DB[project_id]
    project_data.update(
        {
            "source_documents": [
                {"documentType": "business_plan", "originalFileName": "business.pdf", "archiveId": "ctx-contract-a1"}
            ],
            "land": {"address": "서울특별시 중구 세종대로 110", "pnu": "1114010100100010000"},
            "landLedger": {
                "parcels": [
                    {
                        "sequence": 1,
                        "addressFragment": "서울특별시 중구 세종대로 110",
                        "normalizedLotNumber": "110",
                        "pnu": "1114010100100010000",
                    }
                ]
            },
            "market": {"transactionComparables": []},
            "marketability": {"score": 72},
            "feasibility": {"totalSalesRevenue": 100000000000},
            "cashFlow": {"summary": {"maxMinus": -10000000000}},
            "pfStructure": {"tranches": [{"tranche": "Tr.A", "amount": 50000000000}]},
            "riskRegister": {"risks": [{"code": "SENIOR_SHORTFALL", "severity": "critical"}]},
            "creditReviewDecision": {"decision": "hold"},
        }
    )
    upsert_project_record(project_id, project_data)

    pages = [
        "overview",
        "input_package",
        "land",
        "map",
        "marketability",
        "feasibility",
        "cashflow",
        "pf",
        "risk",
        "evidence",
    ]
    for page in pages:
        res = client.get(f"/projects/{project_id}/workspace/context?page={page}&track=pf")
        assert res.status_code == 200
        body = res.json()
        contract = body["pageDataContract"]
        assert contract["contractVersion"] == "realytics-workspace-page-data-contract-v1"
        assert body["normalizedPage"] == contract["page"]
        missing = set(contract["requiredPageDataFields"]) - set(body["pageData"].keys())
        assert not missing, f"{page} missing pageData fields: {missing}"
        assert contract["sourceOfTruth"], f"{page} must document DB/repository source of truth"

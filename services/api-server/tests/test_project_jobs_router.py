from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import pytest

from routers import project_jobs, projects


def test_async_pf_review_uses_tenant_authoritative_project(monkeypatch):
    looked_up = []
    hydrated = []
    submitted = []
    normalized_project = {
        "tenant_id": "tenant-a",
        "project": {"id": "project-a", "name": "Normalized authority"},
    }

    monkeypatch.setattr(
        project_jobs,
        "authorize_request",
        lambda request, permission: {
            "authenticated": True,
            "user": {
                "userId": "analyst-a",
                "tenantId": "tenant-a",
                "role": "analyst",
            }
        },
    )

    def lookup(project_id, tenant_id):
        looked_up.append((project_id, tenant_id))
        return normalized_project if (project_id, tenant_id) == ("project-a", "tenant-a") else None

    def hydrate(project_id, input_data, authoritative_project):
        hydrated.append((project_id, input_data, authoritative_project))
        return {**authoritative_project, "hydrated": True}

    def submit(repository, project_id, source_data, options, *, background):
        submitted.append((repository, project_id, source_data, options, background))
        return {"jobId": "job-a", "status": "queued"}

    monkeypatch.setattr(project_jobs, "submit_pf_review_job", submit)
    app = FastAPI()
    app.include_router(
        project_jobs.build_project_jobs_router(
            project_lookup=lookup,
            source_builder=hydrate,
            orchestration_repository_factory=lambda tenant_id: f"repo:{tenant_id}",
        )
    )

    response = TestClient(app).post(
        "/projects/project-a/orchestrations/pf-review/async",
        json={"options": {"scenario": "base", "requestedBy": "display-only", "actorRoles": []}},
    )

    assert response.status_code == 200
    assert looked_up == [("project-a", "tenant-a")]
    assert hydrated[0][2] is normalized_project
    repository, project_id, source_data, options, background = submitted[0]
    assert repository == "repo:tenant-a"
    assert project_id == "project-a"
    assert source_data["hydrated"] is True
    assert options["tenantId"] == "tenant-a"
    assert options["user_id"] == options["requested_by"] == options["requestedBy"] == "analyst-a"
    assert options["tenant_id"] == "tenant-a"
    assert options["actorRoles"] == ["analyst"]
    assert options["scenario"] == "base"
    assert background is True


def test_async_pf_review_authenticates_before_project_lookup(monkeypatch):
    looked_up = []

    def reject(request, permission):
        raise HTTPException(status_code=401, detail="unauthorized")

    monkeypatch.setattr(project_jobs, "authorize_request", reject)
    app = FastAPI()
    app.include_router(
        project_jobs.build_project_jobs_router(
            project_lookup=lambda project_id, tenant_id: looked_up.append(
                (project_id, tenant_id)
            ),
            source_builder=lambda project_id, input_data, project: project,
            orchestration_repository_factory=lambda tenant_id: object(),
        )
    )

    response = TestClient(app).post(
        "/projects/project-a/orchestrations/pf-review/async",
        json={},
    )

    assert response.status_code == 401
    assert looked_up == []


@pytest.fixture
def formal_pf_api(monkeypatch):
    identity = {
        "authenticated": True, "role": "analyst",
        "user": {"userId": "analyst-a", "tenantId": "tenant-a", "role": "analyst"},
    }
    saved = {"project": {"id": "project-a", "name": "Saved project"}, "_meta": {"tenantId": "tenant-a"}}
    runs = []
    hydration = []

    class Store:
        def get(self, project_id):
            return saved if project_id == "project-a" else None

    def read_source(project_id, payload, authoritative_source):
        assert authoritative_source is saved and project_id == "project-a"
        hydration.append(payload)
        return saved

    def run(_repository, project_id, source, options, **_kwargs):
        assert project_id == "project-a" and source is saved
        runs.append(options)
        return {"status": "accepted"}

    monkeypatch.setattr(projects, "storage_backend", lambda: "postgres")
    monkeypatch.setattr(project_jobs, "storage_backend", lambda: "postgres")
    monkeypatch.setattr(projects, "authorize_request", lambda *_: identity)
    monkeypatch.setattr(project_jobs, "authorize_request", lambda *_: identity)
    monkeypatch.setattr(projects, "enforce_project_tenant_scope", lambda request, project: None)
    monkeypatch.setattr(projects, "project_repository", lambda *_a, **_kw: Store())
    monkeypatch.setattr(projects, "orchestration_repository", lambda *_a, **_kw: object())
    monkeypatch.setattr(projects, "_hydrated_project_source", read_source)
    monkeypatch.setattr(projects, "run_and_save_pf_review_use_case", run)
    monkeypatch.setattr(project_jobs, "submit_pf_review_job", run)
    app = FastAPI()
    app.include_router(projects.router)
    app.include_router(projects.jobs_router)
    return TestClient(app), runs, hydration


@pytest.mark.parametrize("path,workflow", [
    ("/orchestrations/pf-review", {}),
    ("/orchestration/run-workflow", {"workflow": "full_pf_review"}),
    ("/orchestrations/pf-review/async", {}),
])
def test_normalized_formal_pf_accepts_only_saved_project_basis(formal_pf_api, path, workflow):
    api, runs, hydration = formal_pf_api
    endpoint = "/projects/project-a" + path
    unmatched = api.post(endpoint, json={**workflow, "project_data": {"notes": "unsaved notes"}})
    assert unmatched.status_code == 422
    assert unmatched.json()["detail"]["error"] == "formal_pf_requires_saved_project"
    assert not runs and not hydration

    accepted = api.post(endpoint, json={**workflow, "options": {"scenario": "base"}})
    assert accepted.status_code == 200, accepted.text
    assert hydration == [{}]
    assert len(runs) == 1
    options = runs[0]
    assert options["scenario"] == "base"
    assert options["user_id"] == options["requested_by"] == options["requestedBy"] == "analyst-a"
    assert options["tenantId"] == options["tenant_id"] == "tenant-a"
    assert options["actorRoles"] == ["analyst"]


def test_normalized_partial_workflow_retains_the_analysis_input_lane(formal_pf_api, monkeypatch):
    api, runs, hydration = formal_pf_api
    monkeypatch.setattr(projects, "run_workflow_use_case", lambda *_: {"status": "completed"})
    payload = {"workflow": "land_review", "project_data": {"notes": "analysis-only notes"}}
    result = api.post("/projects/project-a/orchestration/run-workflow", json=payload)
    assert result.status_code == 200
    assert hydration == [payload]
    assert not runs



def test_normalized_manual_pf_recovery_does_not_interrupt_durable_jobs(formal_pf_api, monkeypatch):
    api, _, _ = formal_pf_api
    recoveries = []
    monkeypatch.setattr(
        project_jobs, "recover_interrupted_jobs",
        lambda *args, **kwargs: recoveries.append((args, kwargs)),
    )
    response = api.post("/projects/project-a/jobs/recover")
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "pf_review_worker_manages_recovery"
    assert not recoveries



def test_normalized_intake_finalization_requires_separate_pf_review(formal_pf_api, monkeypatch):
    api, runs, hydration = formal_pf_api
    monkeypatch.setattr(projects, "_project_store", lambda: {"project-a": {}})
    finalized = []

    def finalize(_repository, project_id, *, track):
        finalized.append((project_id, track))
        return {"projectId": project_id}

    monkeypatch.setattr(projects, "finalize_project_intake_use_case", finalize)
    blocked = api.post("/projects/project-a/intake/finalize", json={"track": "pf", "run": True})
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["error"] == "formal_pf_requires_separate_review"
    assert not finalized and not runs and not hydration

    accepted = api.post("/projects/project-a/intake/finalize", json={"track": "pf", "run": False})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["analysisRun"] is None
    assert accepted.json()["nextStage"] == "input_review"
    assert finalized == [("project-a", "pf")]
    assert not runs and not hydration


def test_normalized_upload_and_run_stops_before_parsing_or_saving(formal_pf_api, monkeypatch):
    api, runs, _ = formal_pf_api
    monkeypatch.setattr(projects, "_project_store", lambda: {"project-a": {}})

    def unexpected(*args, **kwargs):
        pytest.fail("The separate intake route must handle the original")

    monkeypatch.setattr(projects, "ai_context_from_request", unexpected)
    monkeypatch.setattr(projects, "parse_uploaded_business_plan", unexpected)
    response = api.post(
        "/projects/project-a/upload-and-run",
        files={"file": ("intake.txt", b"Pending input review", "text/plain")},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "formal_pf_requires_separate_review"
    assert not runs

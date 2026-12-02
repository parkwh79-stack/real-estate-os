from copy import deepcopy
from hashlib import sha256

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
import pytest

from agents.orchestration_agent import OrchestrationAgent
from db.object_storage import LocalObjectStorage
from db.repositories.orchestration_repository import PostgresOrchestrationRepository
from db.repositories.project_snapshot_repository import PostgresProjectSnapshotRepository
from routers import projects
from test_postgres_report_publication import _postgres_repository, _structured_report
from use_cases.report_pdf_reference_store import ReportPdfReferenceStore


PROJECT = "project-1"
TENANT = "tenant-a"


@pytest.fixture
def publication(monkeypatch, tmp_path):
    reports, database, transactions = _postgres_repository()
    snapshots = PostgresProjectSnapshotRepository(tenant_id=TENANT, transaction_factory=transactions)
    runs = PostgresOrchestrationRepository(
        tenant_id=TENANT, report_repository=reports, project_snapshot_repository=snapshots,
        transaction_factory=transactions,
    )
    references_path = tmp_path / "objects"
    def actor(request):
        return request.headers.get("x-actor", "checker")

    def auth(request: Request, permission: str):
        if request.headers.get("x-tenant", TENANT) != TENANT:
            raise HTTPException(403)
        user = actor(request)
        if user == "analyst" and permission == "project:review":
            raise HTTPException(403)
        return {
            "authenticated": True,
            "user": {"userId": user, "tenantId": TENANT, "metadata": {
                "principalType": "service" if user == "service" else "human",
            }},
        }

    def step_up(context, *, action):
        if context["user"]["userId"] == "no-mfa":
            raise HTTPException(403, detail={"error": "step_up_required"})

    monkeypatch.setattr(projects, "authoritative_project", lambda *_: {"id": PROJECT})
    monkeypatch.setattr(projects, "authorize_request", auth)
    monkeypatch.setattr(projects, "enforce_project_tenant_scope", lambda *_: None)
    monkeypatch.setattr(projects, "enforce_high_risk_step_up", step_up)
    monkeypatch.setattr(projects, "user_id_from_request", actor)
    monkeypatch.setattr(projects, "tenant_id_from_request", lambda request: request.headers.get("x-tenant", TENANT))
    monkeypatch.setattr(projects, "orchestration_repository", lambda *_: runs)
    monkeypatch.setattr(projects, "project_snapshot_repository", lambda *_: snapshots)
    monkeypatch.setattr(projects, "report_repository", lambda *_: reports)
    monkeypatch.setattr(projects, "_report_pdf_references",
                        lambda: ReportPdfReferenceStore(LocalObjectStorage(references_path)))
    events = []
    monkeypatch.setattr(projects, "record_sensitive_project_event", lambda _request, **event: events.append(event))

    # Isolate unrelated business prerequisites; the report-completeness check
    # and all persistence, PDF, reference, approval and publication code run.
    def readiness(_agent, run):
        passed = run["artifacts"]["qualityCheck"]["pass"] and run.get("fixtureBusinessCheck") is not False
        return {"pass": passed, "blockers": [] if passed else [{"code": "REPORT_COMPLETENESS_PASS"}]}

    monkeypatch.setattr(OrchestrationAgent, "_approval_readiness_gate", readiness)
    app = FastAPI()
    app.include_router(projects.router)

    def new_run(run_id, amount=12345, business_ready=True):
        report = _structured_report()
        report["qualityChecks"]["missingSections"] = []
        report["sectionOrder"] = [{"index": 1, "key": "cover", "title": "검토 요약"}]
        report["sections"]["cover"] = {"검토 금액": amount}
        artifacts = {key: {} for key in (
            "landAgentReview", "developerFeasibility", "feasibility", "pfStructure",
            "marketEvidenceReview", "marketabilityAnalysis", "dataQualityReview",
            "reconciliationGate", "legalPermitReview", "riskAssessment", "riskRegister",
            "creditReviewDecision", "restructuringPlan", "evidenceGraph",
        )}
        artifacts.update(phase11Report={"report": report, "report_markdown": "# 검토 보고서"}, qualityCheck={"pass": False})
        run = runs.save_run(PROJECT, {
            "run_id": run_id, "project_id": PROJECT, "workflow": "pf-review", "status": "completed",
            "executionStatus": "completed", "started_at": "2026-12-02T02:00:00+00:00",
            "completed_at": "2026-12-02T02:01:00+00:00", "approvalStatus": "not_requested",
            "user_id": "maker", "steps": [], "errors": [], "artifacts": artifacts,
            "fixtureBusinessCheck": business_ready,
        }, {"project": {"id": PROJECT, "name": "Synthetic PF project"}})
        report_id = run["artifacts"]["reportRecord"]["report_id"]
        parent = f"/projects/{PROJECT}"
        return f"{parent}/reports/{report_id}", f"{parent}/orchestrations/{run_id}"

    with TestClient(app) as client:
        yield client, new_run, reports, database, runs, events


def review_request(state):
    return {"exportId": state["exportId"], "pdfSha256": state["pdfSha256"],
            "reviewedAllPages": True, "reason": "합성 PDF의 전 페이지와 금액을 확인했습니다."}


def test_saved_pdf_review_approval_publication_and_cross_run_comparison(publication):
    client, new_run, _, database, _, events = publication
    report, run = new_run("run-1")
    candidate = report + "/publication-pdf"
    assert client.get(candidate).json() == {"status": "not_prepared"}
    assert client.post(run + "/approve").status_code == 409
    prepared = client.post(candidate)
    assert prepared.status_code == 200, prepared.text
    state = prepared.json()
    assert state["status"] == "reference_required"
    assert client.post(candidate).json()["exportId"] == state["exportId"]
    download_path = f"{report}/exports/{state['exportId']}/download"
    pdf = client.get(download_path)
    assert pdf.status_code == 200, pdf.text
    assert sha256(pdf.content).hexdigest() == pdf.headers["x-content-sha256"] == state["pdfSha256"]
    assert client.post(report + "/publish").status_code == 409
    assert client.post(run + "/approve").status_code == 409

    data = review_request(state)
    assert client.post(candidate + "/review", json={**data, "reviewedAllPages": False}).status_code == 422
    assert client.post(candidate + "/review", json={**data, "pdfSha256": "0" * 64}).status_code == 409
    for denied in ("service", "analyst", "no-mfa"):
        assert client.post(candidate + "/review", json=data, headers={"x-actor": denied}).status_code == 403
    assert client.get(candidate, headers={"x-tenant": "other"}).status_code == 403
    review = client.post(candidate + "/review", json={**data, "reviewedBy": "forged"})
    assert review.status_code == 200, review.text
    assert review.json()["status"] == "verified"
    assert review.json()["approvalReadinessPass"] is True
    assert client.post(candidate + "/review", json=data).status_code == 200
    assert client.get(run).json()["artifacts"]["approvalReadinessGate"]["pass"] is True
    assert client.post(run + "/approve", headers={"x-actor": "maker"}).status_code == 409
    approved = client.post(run + "/approve", json={"approved_by": "forged"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["approval"]["approved_by"] == "checker"
    assert approved.json()["approval"]["publicationPdf"]["pdfSha256"] == state["pdfSha256"]

    published = client.post(report + "/publish")
    assert published.status_code == 200, published.text
    manifest = published.json()["publication"]
    assert manifest["decisionPackage"]["publicationPdf"] == approved.json()["approval"]["publicationPdf"]
    assert client.post(report + "/publish").json()["publication"] == manifest
    assert len(database.publications) == 1
    assert client.get(candidate).json()["status"] == "published"
    assert client.get(download_path).content == pdf.content
    assert any(event["event_type"] == "pf_report_pdf_reference_reviewed" for event in events)

    second, _ = new_run("run-2")
    current = client.post(second + "/publication-pdf").json()
    assert current["status"] == "verified"
    assert current["baselineId"] == state["baselineId"]
    assert current["pdfSha256"] != state["pdfSha256"]
    third, _ = new_run("run-3", amount=12346)
    assert client.post(third + "/publication-pdf").json()["status"] == "reference_required"


def test_reviewed_pdf_does_not_clear_a_business_blocker(publication):
    client, new_run, _, _, _, _ = publication
    report, run = new_run("run-1", business_ready=False)
    path = report + "/publication-pdf"
    prepared = client.post(path).json()
    reviewed = client.post(path + "/review", json=review_request(prepared)).json()
    assert reviewed["status"] == "verified"
    assert reviewed["approvalReadinessPass"] is False
    assert client.post(run + "/approve").status_code == 409


def test_verified_approval_rejects_concurrent_run_update(publication):
    _, new_run, _, _, runs, _ = publication
    new_run("run-1")
    expected = runs.get(PROJECT, "run-1")
    changed = deepcopy(expected)
    changed["fixtureBusinessCheck"] = False
    runs.save_verified_approval(PROJECT, expected, changed)
    with pytest.raises(ValueError, match="변경"):
        runs.save_verified_approval(PROJECT, expected, deepcopy(expected))
    assert runs.get(PROJECT, "run-1")["fixtureBusinessCheck"] is False

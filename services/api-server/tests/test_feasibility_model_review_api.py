from copy import deepcopy

import pytest

from core.dated_financing import run_dated_financing
from routers import projects
from use_cases.cash_flow_dependencies import financial_input_hash

from test_cash_flow_normalized_route import normalized_cash_flow  # noqa: F401
from test_dated_financing import _scenario as dated_scenario
from test_feasibility_review_authorization import analysis_authority  # noqa: F401
from test_normalized_project_events import normalized_events  # noqa: F401
from test_rental_exit import scenario as rental_scenario


@pytest.mark.parametrize("model,assumptions,metric,expected", [
    ("dated_financing", dated_scenario(), "peakMaturityShortfall", 36_620),
    ("rental_exit", rental_scenario(), "distributableCash", 67),
])
def test_model_review_runs_server_calculation_and_reopens_exact_snapshot(
    normalized_cash_flow, model, assumptions, metric, expected,
):
    authority, _events, client, saved = normalized_cash_flow
    original = deepcopy(authority.row)
    payload = {"model": model, "assumptions": assumptions, "reason": "날짜와 금액 대사"}
    response = client.post("/projects/p/feasibility/model-review", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["summary"][metric] == expected
    assert result["analysisOnly"] and not result["reportEligible"]
    record = saved[0]
    assert record["inputSnapshot"]["assumptions"] == assumptions
    assert record["inputSnapshot"]["financialInputHash"] == result["financialInputHash"]
    assert record["resultSnapshot"]["summary"] == result["summary"]
    assert record["calculationRunId"] == result["calculationRunId"]
    reopened = client.get(f"/projects/p/calculation-runs?engine_key={model}&limit=5")
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["records"] == [record]
    assert authority.row == original


@pytest.mark.parametrize("headers,status", [
    ({"x-test-role": "viewer"}, 403), ({"x-test-tenant": "tenant-b"}, 404),
])
def test_model_review_enforces_project_analysis_permissions(normalized_cash_flow, headers, status):
    _authority, _events, client, saved = normalized_cash_flow
    result = client.post("/projects/p/feasibility/model-review", headers=headers, json={
        "model": "dated_financing", "assumptions": dated_scenario(), "reason": "상환 검토",
    })
    assert result.status_code == status
    assert saved == []
    if status == 404:
        report = client.get("/projects/p/feasibility-input/workbook-reconciliation", headers=headers)
        assert report.status_code == 404


def test_model_review_rejects_unknown_policy_and_missing_inputs(normalized_cash_flow):
    _authority, _events, client, saved = normalized_cash_flow
    for assumptions in ({}, {**dated_scenario(), "reportEligible": True}):
        response = client.post("/projects/p/feasibility/model-review", json={
            "model": "dated_financing", "assumptions": assumptions, "reason": "대출 검토",
        })
        assert response.status_code == 422, response.text
    result = client.get("/projects/p/feasibility-input/workbook-reconciliation")
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "source_unavailable"
    assert saved == []


MODEL_REVIEW = "/projects/p/feasibility/model-review"
DRAW_DOCUMENTS = "/projects/p/feasibility/draw-condition-sources"
DRAW_REVIEW_RUNS = "/projects/p/calculation-runs?engine_key=dated_financing&limit=5"
ARCHIVES = {role: char * 64 for role, char in zip(("agreement", "permit", "fulfillment", "lender"), "abcd")}


@pytest.fixture
def draw_review_project(normalized_cash_flow, monkeypatch):
    authority, events, client, saved = normalized_cash_flow
    authority.row["source_documents"] = [
        {"archiveId": archive_id, "originalFileName": f"{role}.pdf"}
        for role, archive_id in ARCHIVES.items()
    ]

    def resolve(_self, project_id, document):
        assert project_id == "p"
        return {"archiveId": document["archiveId"]}

    monkeypatch.setattr(projects.UploadArchiveRepository, "resolve_view_metadata", resolve)
    return authority, events, client, saved


def _draw_review_payload():
    return {
        "model": "dated_financing",
        "assumptions": dated_scenario(),
        "reason": "인허가 이행 증빙에 따른 선순위 인출 검토",
        "drawConditionReview": {"bindings": [{
            "trancheId": "senior", "drawDate": "2024-02-28",
            "conditions": [{
                "label": "착공 전 조건 이행",
                "agreement": {"archiveId": ARCHIVES["agreement"], "location": "제8조 2항"},
                "permitCondition": {"archiveId": ARCHIVES["permit"], "location": "2쪽 인허가 조건"},
                "fulfillment": {"date": "2024-02-27", "source": {
                    "archiveId": ARCHIVES["fulfillment"], "location": "3쪽 이행 접수"}},
            }],
        }]},
    }


def _draw_review_condition(payload):
    return payload["drawConditionReview"]["bindings"][0]["conditions"][0]


def test_dated_financing_draw_evidence_releases_only_with_timely_lender_confirmation(draw_review_project):
    authority, _events, client, saved = draw_review_project
    original = deepcopy(authority.row)
    payload = _draw_review_payload()
    docs = client.get(DRAW_DOCUMENTS)
    assert docs.status_code == 200, docs.text
    assert docs.headers["cache-control"] == "private, no-store"
    assert {row["archiveId"] for row in docs.json()["documents"]} == set(ARCHIVES.values())

    blocked = client.post(MODEL_REVIEW, json=payload)
    assert blocked.status_code == 200, blocked.text
    result = blocked.json()
    assert result["draws"][0]["reason"] == "conditions_not_met"
    assert result["draws"][0]["undrawnRequest"] == 36_500
    assert result["summary"]["totalDrawn"] == 0
    assert result["summary"]["totalInterestAccrued"] == 0
    assert result["analysisOnly"] and not result["reportEligible"]
    binding = result["drawConditionReview"]["bindings"][0]
    assert binding["status"] == "blocked"
    assert binding["otherConditionsMet"] is True
    assert binding["conditions"][0]["status"] == "lender_confirmation_missing"
    assert binding["conditions"][0]["agreement"]["fileName"] == "agreement.pdf"
    first = deepcopy(saved[0])
    snapshot = first["inputSnapshot"]
    assert snapshot["assumptions"]["tranches"][0]["draws"][0]["conditionsMet"] is False
    assert snapshot["drawConditionSelection"] == payload["drawConditionReview"]
    assert snapshot["drawConditionReview"] == result["drawConditionReview"]
    assert snapshot["reviewedBy"] == "verified-analysis-user"
    assert snapshot["financialInputHash"] == financial_input_hash({
        key: value for key, value in snapshot.items() if key != "financialInputHash"
    })
    assert run_dated_financing(snapshot["assumptions"])["draws"] == result["draws"]
    assert payload["assumptions"]["tranches"][0]["draws"][0]["conditionsMet"] is True

    condition = _draw_review_condition(payload)
    condition["lenderConfirmation"] = {"date": "2024-03-01", "source": {
        "archiveId": ARCHIVES["lender"], "location": "대주 확인서 1쪽"}}
    late = client.post(MODEL_REVIEW, json=payload)
    assert late.status_code == 200, late.text
    late_result = late.json()
    assert late_result["draws"][0]["reason"] == "conditions_not_met"
    assert late_result["drawConditionReview"]["bindings"][0]["conditions"][0]["status"] == "confirmed_after_draw"

    condition["lenderConfirmation"]["date"] = "2024-02-28"
    timely = client.post(MODEL_REVIEW, json=payload)
    assert timely.status_code == 200, timely.text
    funded = timely.json()
    assert funded["draws"][0]["reason"] is None
    assert funded["draws"][0]["drawn"] == 36_500
    assert funded["summary"]["totalInterestAccrued"] == 120
    assert funded["summary"]["peakMaturityShortfall"] == 36_620
    assert funded["drawConditionReview"]["bindings"][0]["conditions"][0]["status"] == "met"
    assert funded["financialInputHash"] != result["financialInputHash"]
    assert authority.row == original

    authority.row["source_documents"].pop()
    restored = client.get(DRAW_REVIEW_RUNS).json()["records"]
    assert restored[-1] == first
    assert restored[0]["resultSnapshot"]["drawConditionReview"] == funded["drawConditionReview"]
    assert client.post(MODEL_REVIEW, json=payload).status_code == 422
    assert len(saved) == 3


def test_draw_evidence_cannot_be_forged_or_used_for_an_unbound_draw(draw_review_project):
    _authority, _events, client, saved = draw_review_project
    payload = _draw_review_payload()
    assert client.get(DRAW_DOCUMENTS, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    assert client.post(MODEL_REVIEW, json=payload, headers={"x-test-role": "viewer"}).status_code == 403

    foreign = deepcopy(payload)
    _draw_review_condition(foreign)["agreement"]["archiveId"] = "f" * 64
    unbound = deepcopy(payload)
    unbound["drawConditionReview"]["bindings"][0]["drawDate"] = "2024-02-29"
    forged = deepcopy(payload)
    _draw_review_condition(forged)["permitCondition"]["fileName"] = "fake-approved.pdf"
    for attempt in (foreign, unbound, forged, {**payload, "model": "rental_exit"}):
        response = client.post(MODEL_REVIEW, json=attempt)
        assert response.status_code == 422, response.text
    assert saved == []

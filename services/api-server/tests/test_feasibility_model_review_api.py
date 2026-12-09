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


def test_saved_diagnosis_uses_same_run_and_keeps_tenant_and_ai_permissions(normalized_cash_flow, monkeypatch):
    authority, _events, client, saved = normalized_cash_flow
    response = client.post("/projects/p/cash-flow/run", json={})
    assert response.status_code == 200, response.text
    run = next(record for record in saved if record["engineKey"] == "cash_flow_engine")
    original = deepcopy((authority.row, saved))

    def scoped_lookup(_self, project_id, run_id):
        assert project_id == "p"
        return deepcopy(run) if run_id == run["calculationRunId"] else None

    monkeypatch.setattr(projects.PostgresCalculationRunRepository, "get_run", scoped_lookup, raising=False)
    endpoint = f"/projects/p/feasibility/model-review/{run['calculationRunId']}/diagnosis"
    reader = {"x-test-role": "viewer"}
    diagnosis = client.post(endpoint, headers=reader)
    assert diagnosis.status_code == 200, diagnosis.text
    assert diagnosis.headers["cache-control"] == "private, no-store"
    assert diagnosis.json()["calculationRunId"] == run["calculationRunId"]
    assert diagnosis.json()["financialInputHash"] == run["financialInputHash"]
    assert diagnosis.json()["reportEligible"] is False
    assert client.post(endpoint + "?use_local_ai=true", headers=reader).status_code == 403
    assert client.post(endpoint, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    assert client.post("/projects/p/feasibility/model-review/foreign-run/diagnosis").status_code == 404
    assert (authority.row, saved) == original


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


def _permit_schedule_payload():
    assumptions = dated_scenario(openingRepaymentCash=75_000)
    return {
        "model": "dated_financing",
        "assumptions": assumptions,
        "reason": "인허가 지연에 따른 공사비와 PF 인출 검토",
        "permitScheduleReview": {
            "baselinePermitDate": "2024-02-28", "revisedPermitDate": "2024-03-04",
            "permitSource": {"archiveId": ARCHIVES["permit"], "location": "2쪽 기준 공정"},
            "openingOperatingCash": 1_000,
            "operatingCashMovements": [
                {"movementId": "construction-1", "label": "공사비 1차", "date": "2024-02-28",
                 "kind": "construction_payment", "amount": 30_000, "shiftWithPermit": True,
                 "source": {"archiveId": ARCHIVES["fulfillment"], "location": "3쪽 지급표"}},
                {"movementId": "fixed-1", "label": "고정 관리비", "date": "2024-03-01",
                 "kind": "other_payment", "amount": 5_000, "shiftWithPermit": False},
                {"movementId": "receipt-1", "label": "사업 수입", "date": "2024-03-05",
                 "kind": "receipt", "amount": 2_000, "shiftWithPermit": False},
            ],
            "operatingDraws": [{"trancheId": "senior", "drawDate": "2024-02-28", "shiftWithPermit": True}],
        },
    }


def test_permit_schedule_delay_saves_both_financing_inputs_and_operating_shortfall(draw_review_project):
    authority, _events, client, saved = draw_review_project
    original = deepcopy(authority.row)
    payload = _permit_schedule_payload()
    payload["assumptions"]["tranches"][0]["drawAvailableThrough"] = "2024-03-02"
    response = client.post(MODEL_REVIEW, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    comparison = result["permitScheduleReview"]
    assert result["analysisOnly"] and not result["reportEligible"]
    assert comparison["delayDays"] == 5
    assert comparison["permitSource"]["fileName"] == "permit.pdf"
    assert comparison["movedPayments"][0]["revisedDate"] == "2024-03-04"
    assert comparison["movedPayments"][0]["source"]["fileName"] == "fulfillment.pdf"
    assert comparison["movedDraws"][0]["revisedDate"] == "2024-03-04"
    assert comparison["baseline"]["summary"]["firstOperatingShortfallDate"] is None
    revised = comparison["revised"]
    assert revised["summary"]["firstOperatingShortfallDate"] == "2024-03-01"
    assert revised["summary"]["peakOperatingShortfall"] == 34_000
    assert revised["summary"]["endingOperatingCash"] == -32_000
    assert revised["summary"]["peakMaturityShortfall"] == 0
    assert revised["draws"][0]["reason"] == "outside_draw_window"
    assert revised["summary"]["totalOperatingDrawn"] == 0
    assert comparison["baseline"]["summary"]["totalInterestAccrued"] == 120
    assert revised["summary"]["totalInterestAccrued"] == 0

    record = saved[0]
    snapshot = record["inputSnapshot"]
    assert snapshot["assumptions"] == payload["assumptions"]
    assert snapshot["revisedAssumptions"]["tranches"][0]["drawAvailableThrough"] == "2024-03-02"
    assert snapshot["permitScheduleSelection"] == payload["permitScheduleReview"]
    assert snapshot["reviewedBy"] == "verified-analysis-user"
    assert snapshot["financialInputHash"] == financial_input_hash({
        key: value for key, value in snapshot.items() if key != "financialInputHash"
    })
    assert run_dated_financing(snapshot["revisedAssumptions"])["draws"][0]["reason"] == "outside_draw_window"
    assert client.get(DRAW_REVIEW_RUNS).json()["records"] == [record]
    assert authority.row == original


def test_permit_schedule_applies_same_evidence_dates_to_both_draw_dates(draw_review_project):
    _authority, _events, client, saved = draw_review_project
    payload = _permit_schedule_payload()
    payload["drawConditionReview"] = _draw_review_payload()["drawConditionReview"]
    _draw_review_condition(payload)["lenderConfirmation"] = {"date": "2024-03-01", "source": {
        "archiveId": ARCHIVES["lender"], "location": "대주 확인서 1쪽"}}
    response = client.post(MODEL_REVIEW, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    snapshot = saved[0]["inputSnapshot"]
    assert snapshot["assumptions"]["tranches"][0]["draws"][0]["conditionsMet"] is False
    assert snapshot["revisedAssumptions"]["tranches"][0]["draws"][0]["conditionsMet"] is True
    assert snapshot["drawConditionSelection"] == payload["drawConditionReview"]
    assert result["drawConditionReview"]["bindings"][0]["conditions"][0]["status"] == "confirmed_after_draw"
    assert result["permitScheduleReview"]["revised"]["summary"]["totalOperatingDrawn"] == 36_500
    assert result["permitScheduleReview"]["revised"]["summary"]["totalInterestAccrued"] == 70

    payload["permitScheduleReview"]["permitSource"]["archiveId"] = "f" * 64
    assert client.post(MODEL_REVIEW, json=payload).status_code == 422
    assert client.post(MODEL_REVIEW, json={**payload, "model": "rental_exit"}).status_code == 422
    assert len(saved) == 1


@pytest.mark.parametrize("role,allowed", [("analyst", True), ("viewer", False)])
def test_workbook_monthly_capture_respects_evidence_read_permission(normalized_cash_flow, monkeypatch, role, allowed):
    from use_cases import workbook_input_reconciliation

    _authority, _events, client, saved = normalized_cash_flow

    def reconcile(project, *, include_source_cash_flow):
        assert project["id"] == "p"
        return {"sourceDetailsAllowed": include_source_cash_flow}

    monkeypatch.setattr(workbook_input_reconciliation, "reconcile_workbook_inputs", reconcile)
    result = client.get("/projects/p/feasibility-input/workbook-reconciliation", headers={"x-test-role": role})
    assert result.status_code == 200, result.text
    assert result.json() == {"sourceDetailsAllowed": allowed}
    assert result.headers["cache-control"] == "private, no-store"
    assert saved == []

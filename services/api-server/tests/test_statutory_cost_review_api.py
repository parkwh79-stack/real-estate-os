from copy import deepcopy

import pytest

from agents.cash_flow_engine import cash_flow_cost_schedule_for_review

from routers import projects
from test_cash_flow_normalized_route import normalized_cash_flow  # noqa: F401
from test_feasibility_review_authorization import analysis_authority  # noqa: F401
from test_normalized_project_events import normalized_events  # noqa: F401
from test_school_site_public_reference import official_viewer  # noqa: F401
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.cash_flow_comparison import compare_cash_flow_runs


ARCHIVE = "a" * 64
FEE = 25_000


@pytest.fixture
def statutory_api(normalized_cash_flow, monkeypatch):
    authority, _events, client, saved = normalized_cash_flow
    authority.row["source_documents"] = [{"archiveId": ARCHIVE, "originalFileName": "부담금 고지서.pdf"}]
    monkeypatch.setattr(projects.PostgresCalculationRunRepository, "get_run",
                        lambda _repository, project_id, run_id: next(
                            (deepcopy(row) for row in saved
                             if row["projectId"] == project_id and row["calculationRunId"] == run_id), None),
                        raising=False)
    monkeypatch.setattr(projects.UploadArchiveRepository, "resolve_view_metadata",
                        lambda _repository, project_id, document: {"archiveId": document["archiveId"]}
                        if project_id == "p" else None)
    result = client.post("/projects/p/cash-flow/run", json={})
    assert result.status_code == 200, result.text
    base = result.json()
    payload = {
        "baseCalculationRunId": base["calculationRunId"],
        "expectedFinancialInputHash": base["financialInputHash"],
        "items": [{
            "key": "school_site_charge", "inclusion": "additional", "amountKrw": FEE,
            "amountKind": "notified", "paymentMonthIndex": 2,
            "archiveId": ARCHIVE, "location": "고지서 2쪽",
            "reason": "원본 사업비 소계에서 해당 고지액 미포함 확인",
        }],
    }
    return authority, client, saved, base, payload


@pytest.mark.parametrize("inclusion,delta", [("additional", FEE), ("included", 0), ("not_applicable", 0)])
def test_cost_review_saves_month_totals_and_reopens_exact_input(statutory_api, inclusion, delta):
    authority, client, saved, base, payload = statutory_api
    existing_project = deepcopy(authority.row)
    preview = client.get("/projects/p/statutory-cost-review")
    assert preview.status_code == 200, preview.text
    assert preview.json()["documents"] == [{"archiveId": ARCHIVE, "fileName": "부담금 고지서.pdf"}]
    assert preview.json()["basisRuns"][0]["calculationRunId"] == base["calculationRunId"]
    assert all(item["amountKrw"] is None for item in preview.json()["items"])
    before = len(saved)

    payload["items"][0]["inclusion"] = inclusion
    if inclusion == "not_applicable":
        payload["items"][0].update(amountKrw=None, amountKind=None, paymentMonthIndex=None)
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["analysisOnly"] and not result["reportEligible"]
    assert result["summary"]["totalProjectCost"] == pytest.approx(base["summary"]["totalProjectCost"] + delta)
    for base_row, next_row in zip(base["monthlyCashFlow"], result["monthlyCashFlow"], strict=True):
        assert next_row["cashOut"]["otherCost"] == pytest.approx(
            base_row["cashOut"]["otherCost"] + (delta if base_row["monthIndex"] == 2 else 0)
        )

    run_id = result["calculationRunId"]
    opened = client.get(f"/projects/p/calculation-runs/{run_id}")
    assert opened.status_code == 200, opened.text
    snapshot = opened.json()["inputSnapshot"]
    assert opened.json()["resultSnapshot"]["summary"] == result["summary"]
    base_record = next(row for row in saved if row["calculationRunId"] == base["calculationRunId"])
    comparison = compare_cash_flow_runs(base_record, opened.json())
    assert comparison["status"] != "incompatible"
    metrics = {row["key"]: row for row in comparison["metrics"]}
    assert metrics["totalProjectCost"]["delta"] == pytest.approx(delta)
    assert metrics["developmentProfit"]["delta"] == pytest.approx(-delta)
    assert snapshot["statutoryCostSelection"]["additionalCostKrw"] == delta
    assert snapshot["statutoryCostSelection"]["baseCalculationRunId"] == base["calculationRunId"]
    assert snapshot["statutoryCostSelection"]["baseFinancialInputHash"] == base["financialInputHash"]
    item = snapshot["statutoryCostSelection"]["items"][0]
    assert item["sourceLocator"] == {"archiveId": ARCHIVE, "fileName": "부담금 고지서.pdf", "location": "고지서 2쪽"}
    assert item["inclusion"] == inclusion
    assert item["legalBasis"]["editionStatus"] == "event_unconfirmed"
    assert item["legalBasis"]["edition"] is None
    assert item["applicability"] == "unknown"
    assert snapshot.pop("financialInputHash") == financial_input_hash(snapshot) == result["financialInputHash"]
    assert authority.row == existing_project
    assert len(saved) > before
    # Retrying from the original basis never adds previously selected amounts.
    repeat = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert repeat.status_code == 200
    assert repeat.json()["summary"] == result["summary"]


@pytest.mark.parametrize(("change", "status"), [
    ({"expectedFinancialInputHash": "b" * 64}, 409),
    ({"baseCalculationRunId": "some-other-project-run"}, 404),
    ({"paymentMonthIndex": 600}, 422),
    ({"paymentMonthIndex": None}, 422),
    ({"archiveId": "b" * 64}, 422),
    ({"amountKrw": 0}, 422),
    ({"inclusion": "not_applicable"}, 422),
])
def test_rejects_unbound_or_invalid_selections_without_a_saved_run(statutory_api, change, status):
    _authority, client, saved, _base, payload = statutory_api
    before = len(saved)
    target = payload if next(iter(change)) in payload else payload["items"][0]
    target.update(change)
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert response.status_code == status, response.text
    assert len(saved) == before


def _dated_notice_basis(statutory_api):
    authority, client, saved, _base, payload = statutory_api
    authority.row["schedule"]["construction_start"] = {"plannedDate": "2025-01-31", "monthIndex": 0}
    result = client.post("/projects/p/cash-flow/run", json={})
    assert result.status_code == 200, result.text
    base = result.json()
    payload.update(baseCalculationRunId=base["calculationRunId"], expectedFinancialInputHash=base["financialInputHash"])
    payload["items"][0].update(
        paymentMonthIndex=None, noticeDates={"issuedOn": "2025-01-30", "dueOn": "2025-03-01"},
    )
    return authority, client, saved, base, payload


def test_noticed_charge_uses_saved_calendar_m0_and_keeps_price_selection(statutory_api):
    authority, client, records, base, payload = _dated_notice_basis(statutory_api)
    baseline = next(row for row in records if row["calculationRunId"] == base["calculationRunId"])
    # This verified repository fixture stands in for the preceding approved-price review.
    price_selection = {"schemaVersion": "realytics-approved-sale-price-selection-v1",
                        "sourceLocator": {"archiveId": ARCHIVE, "location": "승인 분양가표"}}
    baseline["inputSnapshot"]["approvedSalePriceSelection"] = price_selection
    baseline["inputSnapshot"].pop("financialInputHash")
    base_hash = financial_input_hash(baseline["inputSnapshot"])
    baseline["inputSnapshot"]["financialInputHash"] = baseline["financialInputHash"] = base_hash
    payload["expectedFinancialInputHash"] = base_hash

    before = deepcopy(baseline)
    before_project = deepcopy(authority.row)
    basis_response = client.get("/projects/p/statutory-cost-review")
    assert basis_response.status_code == 200, basis_response.text
    assert basis_response.json()["basisRuns"][0]["calendarBaseMonth"] == "2025-01"

    endpoint = "/projects/p/statutory-cost-review/calculate"
    response = client.post(endpoint, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    retrieved = client.get(f"/projects/p/calculation-runs/{result['calculationRunId']}").json()
    snapshot = retrieved["inputSnapshot"]
    item = snapshot["statutoryCostSelection"]["items"][0]
    assert item["noticeDates"] == payload["items"][0]["noticeDates"]
    assert item["noticeCashFlowTiming"] == {"calendarBaseMonth": "2025-01", "paymentMonthIndex": 2}
    assert item["paymentMonthIndex"] == 2
    assert item["amountRecords"]["notified"]["noticeDates"] == item["noticeDates"]
    assert item["amountRecords"]["notified"]["noticeCashFlowTiming"] == item["noticeCashFlowTiming"]
    assert snapshot["approvedSalePriceSelection"] == price_selection
    assert snapshot["productMix"] == before["inputSnapshot"]["productMix"]
    assert result["analysisOnly"] and not result["reportEligible"]
    for prior_row, new_row in zip(base["monthlyCashFlow"], result["monthlyCashFlow"], strict=True):
        assert new_row["cashIn"] == prior_row["cashIn"]
        assert new_row["cashOut"]["otherCost"] == pytest.approx(
            prior_row["cashOut"]["otherCost"] + (FEE if prior_row["monthIndex"] == 2 else 0)
        )
    assert baseline == before
    assert authority.row == before_project
    payload["previousReviewCalculationRunId"] = result["calculationRunId"]
    payload["items"][0]["noticeDates"]["dueOn"] = "2025-02-28"
    revised = client.post(endpoint, json=payload)
    assert revised.status_code == 200, revised.text
    revised_snapshot = client.get(f"/projects/p/calculation-runs/{revised.json()['calculationRunId']}").json()["inputSnapshot"]
    revised_item = revised_snapshot["statutoryCostSelection"]["items"][0]
    assert revised_item["paymentMonthIndex"] == 1
    assert revised_item["previousAdoption"]["noticeDates"]["dueOn"] == "2025-03-01"
    assert revised_item["previousAdoption"]["noticeCashFlowTiming"]["paymentMonthIndex"] == 2
    assert revised_snapshot["statutoryCostSelection"]["additionalCostKrw"] == FEE


@pytest.mark.parametrize("case, expected", [
    ("relative_basis", 409), ("conflicting_month", 422), ("after_schedule", 422),
    ("before_schedule", 422), ("before_issue", 422), ("invalid_date", 422), ("not_a_notice", 422),
])
def test_notice_due_date_rejects_wrong_calendar_or_evidence_without_saving(statutory_api, case, expected):
    _authority, client, saved, _base, payload = statutory_api if case == "relative_basis" else _dated_notice_basis(statutory_api)
    item = payload["items"][0]
    item.setdefault("noticeDates", {"issuedOn": "2025-01-30", "dueOn": "2025-03-01"})
    if case == "relative_basis":
        item["paymentMonthIndex"] = None
    elif case == "conflicting_month":
        item["paymentMonthIndex"] = 1
    elif case == "after_schedule":
        item["noticeDates"]["dueOn"] = "2099-03-01"
    elif case == "before_schedule":
        item["noticeDates"] = {"issuedOn": "2024-11-01", "dueOn": "2024-12-20"}
    elif case == "before_issue":
        item["noticeDates"]["dueOn"] = "2025-01-29"
    elif case == "invalid_date":
        item["noticeDates"]["dueOn"] = "2025-02-29"
    elif case == "not_a_notice":
        item["amountKind"] = "estimate"
    before = deepcopy(saved)
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert response.status_code == expected, response.text
    assert saved == before


def test_included_notice_records_dates_without_additional_spend_or_calendar_mapping(statutory_api):
    _authority, client, _records, base, payload = statutory_api
    payload["items"][0].update(
        inclusion="included", paymentMonthIndex=None, noticeDates={"issuedOn": "2025-01-01", "dueOn": "2025-03-03"},
    )
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["summary"] == base["summary"]
    assert result["monthlyCashFlow"] == base["monthlyCashFlow"]
    record = client.get(f"/projects/p/calculation-runs/{result['calculationRunId']}").json()
    item = record["inputSnapshot"]["statutoryCostSelection"]["items"][0]
    assert item["noticeDates"]["dueOn"] == "2025-03-03"
    assert item["paymentMonthIndex"] is None
    assert "noticeCashFlowTiming" not in item


def _replaceable_school_charge_basis(statutory_api, *, source_breakdown=None, extra_other_cost=0):
    authority, client, records, base, payload = _dated_notice_basis(statutory_api)
    existing = 50_000
    record = next(row for row in records if row["calculationRunId"] == base["calculationRunId"])
    snapshot = record["inputSnapshot"]
    schedule, _ = cash_flow_cost_schedule_for_review(snapshot)
    rows = [{"monthIndex": index, **row} for index, row in enumerate(schedule)]
    rows[1]["otherCost"] -= existing + extra_other_cost
    rows.append({
        "monthIndex": 1, "otherCost": existing + extra_other_cost,
        "sourceBreakdown": {"학교용지부담금": existing} if source_breakdown is None else source_breakdown,
        "sourceLocator": {"archiveId": ARCHIVE, "location": "사업수지!K116"},
    })
    snapshot["costSchedule"] = {"rows": rows, "approvalStatus": "unapproved"}
    snapshot.pop("financialInputHash")
    record["financialInputHash"] = snapshot["financialInputHash"] = financial_input_hash(snapshot)
    payload["expectedFinancialInputHash"] = record["financialInputHash"]
    payload["items"][0].update(
        inclusion="replace_existing", replaceExisting={"expectedAmountKrw": existing, "expectedMonthIndex": 1},
    )
    return authority, client, records, base, payload, existing


def test_separately_scheduled_school_charge_moves_to_notice_month_and_applies_only_change(statutory_api):
    _authority, client, records, base, payload, existing = _replaceable_school_charge_basis(statutory_api)
    baseline = next(row for row in records if row["calculationRunId"] == base["calculationRunId"])
    intact = deepcopy(baseline)
    listed = client.get("/projects/p/statutory-cost-review").json()["basisRuns"][0]
    assert listed["replaceableSchoolSiteCharge"] == {
        "previousAmountKrw": existing, "previousMonthIndex": 1,
        "sourceLocator": {"archiveId": ARCHIVE, "location": "사업수지!K116"},
    }
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["analysisOnly"] and not result["reportEligible"]
    assert result["summary"]["totalProjectCost"] == pytest.approx(base["summary"]["totalProjectCost"] + FEE - existing)
    for prior, changed in zip(base["monthlyCashFlow"], result["monthlyCashFlow"], strict=True):
        delta = {1: -existing, 2: FEE}.get(prior["monthIndex"], 0)
        assert changed["cashOut"]["otherCost"] == pytest.approx(prior["cashOut"]["otherCost"] + delta)
        assert changed["cashIn"]["salesCollection"] == prior["cashIn"]["salesCollection"]
    reopened = client.get(f"/projects/p/calculation-runs/{result['calculationRunId']}").json()
    selection = reopened["inputSnapshot"]["statutoryCostSelection"]
    assert selection["netChangeKrw"] == selection["replacementDifferenceKrw"] == FEE - existing
    assert selection["additionalCostKrw"] == 0
    assert selection["items"][0]["replacement"] == {**listed["replaceableSchoolSiteCharge"], "deltaKrw": FEE - existing}
    assert selection["items"][0]["paymentMonthIndex"] == 2
    assert baseline == intact


def test_split_notice_replaces_all_identified_rows_and_reopens_with_installment_sources(statutory_api):
    _authority, client, records, base, payload, existing = _replaceable_school_charge_basis(statutory_api)
    record = next(row for row in records if row["calculationRunId"] == base["calculationRunId"])
    snapshot = record["inputSnapshot"]
    rows = snapshot["costSchedule"]["rows"]
    rows[2]["otherCost"] -= existing
    rows.append({
        "monthIndex": 2, "otherCost": existing, "sourceBreakdown": {"학교용지부담금": existing},
        "sourceLocator": {"archiveId": ARCHIVE, "location": "사업수지!L116"},
    })
    snapshot.pop("financialInputHash")
    snapshot["financialInputHash"] = record["financialInputHash"] = financial_input_hash(snapshot)
    payload["expectedFinancialInputHash"] = record["financialInputHash"]
    item = payload["items"][0]
    item.pop("replaceExisting")
    item.pop("noticeDates")
    listed = client.get("/projects/p/statutory-cost-review").json()["basisRuns"][0]
    assert listed["replaceableSchoolSiteCharge"] is None
    item["replaceExistingSchedule"] = [{
        "sourceRowIndex": row["sourceRowIndex"], "expectedAmountKrw": row["previousAmountKrw"],
        "expectedMonthIndex": row["previousMonthIndex"],
    } for row in listed["replaceableCosts"]["school_site_charge"]]
    item["noticeSchedule"] = {"issuedOn": "2025-01-03", "installments": [
        {"dueOn": "2025-02-12", "amountKrw": 100, "location": "고지서 1쪽 1회"},
        {"dueOn": "2025-03-17", "amountKrw": FEE - 100, "location": "고지서 1쪽 2회"},
    ]}
    wrong = deepcopy(payload)
    wrong["items"][0]["noticeSchedule"]["installments"][0]["amountKrw"] += 1
    assert client.post("/projects/p/statutory-cost-review/calculate", json=wrong).status_code == 422
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["summary"]["totalProjectCost"] == pytest.approx(base["summary"]["totalProjectCost"] + FEE - 2 * existing)
    reopened = client.get(f"/projects/p/calculation-runs/{result['calculationRunId']}").json()
    saved = reopened["inputSnapshot"]["statutoryCostSelection"]["items"][0]
    assert [row["paymentMonthIndex"] for row in saved["noticeSchedule"]["installments"]] == [1, 2]
    assert [row["sourceLocator"]["location"] for row in saved["noticeSchedule"]["installments"]] == [
        "고지서 1쪽 1회", "고지서 1쪽 2회",
    ]
    assert saved["replacement"]["previousAmountKrw"] == 2 * existing


@pytest.mark.parametrize(("source_breakdown", "extra_other_cost", "stale"), [
    ({"제세공과금": 50_000}, 0, False),
    ({"학교용지부담금": 50_000, "다른 비용": 1_000}, 1_000, False),
    ({"학교용지부담금 포함 제세공과금": 50_000}, 0, False),
    (None, 0, True),
])
def test_school_notice_replacement_rejects_subtotals_and_stale_existing_amount(
    statutory_api, source_breakdown, extra_other_cost, stale,
):
    _authority, client, records, _base, payload, _existing = _replaceable_school_charge_basis(
        statutory_api, source_breakdown=source_breakdown, extra_other_cost=extra_other_cost,
    )
    if stale:
        payload["items"][0]["replaceExisting"]["expectedAmountKrw"] += 1
    else:
        assert client.get("/projects/p/statutory-cost-review").json()["basisRuns"][0]["replaceableSchoolSiteCharge"] is None
    existing_records = deepcopy(records)
    result = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert result.status_code == 409, result.text
    assert not result.json().get("calculationRunId")
    assert records == existing_records


def test_cannot_compound_selected_scenario_or_reassert_adoption_through_generic_replay(statutory_api):
    _authority, client, saved, _base, payload = statutory_api
    accepted = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert accepted.status_code == 200, accepted.text
    stored = next(row for row in saved if row["calculationRunId"] == accepted.json()["calculationRunId"])
    payload.update(baseCalculationRunId=stored["calculationRunId"], expectedFinancialInputHash=stored["financialInputHash"])
    assert client.post("/projects/p/statutory-cost-review/calculate", json=payload).status_code == 409

    forged_document = deepcopy(stored["inputSnapshot"])
    forged_document.pop("financialInputHash")
    generic = client.post("/projects/p/cash-flow/run", json=forged_document)
    assert generic.status_code == 400, generic.text


@pytest.mark.parametrize(("headers", "status"), [({"x-test-role": "viewer"}, 403), ({"x-test-tenant": "tenant-b"}, 404)])
def test_selection_is_project_and_role_scoped(statutory_api, headers, status):
    _authority, client, saved, base, payload = statutory_api
    before = len(saved)
    response = client.post("/projects/p/statutory-cost-review/calculate", json=payload, headers=headers)
    assert response.status_code == status, response.text
    if status == 404:
        assert client.get(f"/projects/p/calculation-runs/{base['calculationRunId']}", headers=headers).status_code == 404
    assert len(saved) == before


@pytest.mark.parametrize(("source_period", "accepted"), [("사업승인", False), ("M0", True)])
def test_adoption_requires_months_and_keeps_existing_explicit_row_sources(statutory_api, source_period, accepted):
    _authority, client, saved, base, payload = statutory_api
    snapshot = deepcopy(next(row["inputSnapshot"] for row in saved if row["calculationRunId"] == base["calculationRunId"]))
    snapshot.pop("financialInputHash")
    snapshot.pop("periodBasis", None)
    schedule, _provenance = cash_flow_cost_schedule_for_review(snapshot)
    locator = {"sheetName": "Cash", "cell": "K5", "sourceDocument": "원본.xlsx"}
    rows = [{"monthIndex": index, **row} for index, row in enumerate(schedule)]
    rows[0].update(period=source_period, sourceLocator=locator)
    snapshot["costSchedule"] = {"rows": rows}
    stored = client.post("/projects/p/cash-flow/run", json=snapshot)
    assert stored.status_code == 200, stored.text
    run_id = stored.json()["calculationRunId"]
    available = client.get("/projects/p/statutory-cost-review").json()["basisRuns"]
    assert any(row["calculationRunId"] == run_id for row in available) is accepted
    payload.update(baseCalculationRunId=run_id, expectedFinancialInputHash=stored.json()["financialInputHash"])
    result = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    if not accepted:
        assert result.status_code == 409, result.text
    else:
        assert result.status_code == 200, result.text
        adopted = next(row for row in saved if row["calculationRunId"] == result.json()["calculationRunId"])
        assert adopted["inputSnapshot"]["costSchedule"]["rows"][0] == rows[0]
        assert adopted["inputSnapshot"]["costSchedule"]["rows"][-1]["monthIndex"] == 2


@pytest.mark.parametrize(("included", "status"), [(0, 200), (FEE, 422)])
def test_an_existing_positive_charge_blocks_double_count_but_zero_does_not(statutory_api, included, status):
    _authority, client, saved, base, payload = statutory_api
    snapshot = deepcopy(next(row["inputSnapshot"] for row in saved if row["calculationRunId"] == base["calculationRunId"]))
    snapshot.pop("financialInputHash")
    schedule, _provenance = cash_flow_cost_schedule_for_review(snapshot)
    rows = [{"monthIndex": index, **row} for index, row in enumerate(schedule)]
    rows[1]["sourceBreakdown"] = {"학교 용지 부담금": included}
    snapshot["costSchedule"] = rows
    stored = client.post("/projects/p/cash-flow/run", json=snapshot)
    assert stored.status_code == 200, stored.text
    payload.update(baseCalculationRunId=stored.json()["calculationRunId"], expectedFinancialInputHash=stored.json()["financialInputHash"])
    assert client.post("/projects/p/statutory-cost-review/calculate", json=payload).status_code == status


def test_school_legal_basis_and_actual_event_source_round_trip(statutory_api, monkeypatch):
    from use_cases import school_site_law_basis as law
    from test_school_site_law_basis import LawRuntime

    authority, client, saved, base, payload = statutory_api
    event_archive = "c" * 64
    authority.row["source_documents"].append({"archiveId": event_archive, "originalFileName": "사업계획 승인서.pdf"})
    before_project = deepcopy(authority.row)
    runtime = LawRuntime()
    monkeypatch.setattr(law, "build_legal_intelligence_service", lambda **kwargs: runtime)
    event = {"status": "actual", "kind": "approval", "eventDate": "2025-07-31",
             "archiveId": event_archive, "location": "1쪽 승인일"}
    endpoint = "/projects/p/statutory-cost-review/school-site-law-basis"
    assert client.post(endpoint, headers={"x-test-tenant": "tenant-b"}, json=event).status_code == 404
    assert client.post(endpoint, json={**event, "archiveId": "d" * 64}).status_code == 422
    assert not runtime.calls

    preview = client.post(endpoint, json=event)
    assert preview.status_code == 200, preview.text
    law_basis = preview.json()
    assert law_basis["editionStatus"] == "edition_verified"
    assert law_basis["applicability"] == "unknown"
    payload["schoolSiteEvent"] = {**event, "expectedBasisHash": law_basis["basisHash"]}

    runtime.mismatched_detail = True
    before_count = len(saved)
    assert client.post("/projects/p/statutory-cost-review/calculate", json=payload).status_code == 409
    assert len(saved) == before_count

    runtime.mismatched_detail = False
    changed = client.post("/projects/p/statutory-cost-review/calculate", json=payload)
    assert changed.status_code == 200, changed.text
    reopened = client.get("/projects/p/calculation-runs/" + changed.json()["calculationRunId"]).json()
    snapshot = reopened["inputSnapshot"]
    item = snapshot["statutoryCostSelection"]["items"][0]
    assert item["legalBasis"] == law_basis
    assert item["applicability"] == "unknown"
    assert snapshot.pop("financialInputHash") == financial_input_hash(snapshot)
    assert ARCHIVE in snapshot["inputEvidenceIds"] and event_archive in snapshot["inputEvidenceIds"]
    assert changed.json()["summary"]["totalProjectCost"] == pytest.approx(base["summary"]["totalProjectCost"] + FEE)
    assert authority.row == before_project



def test_same_school_cost_can_change_amount_and_month_without_compounding(statutory_api):
    _authority, client, records, base, payload = statutory_api
    endpoint = "/projects/p/statutory-cost-review/calculate"
    payload["items"][0].update(amountKind="estimate", paymentMonthIndex=1)
    estimated = client.post(endpoint, json=payload)
    assert estimated.status_code == 200, estimated.text
    original_run_id = estimated.json()["calculationRunId"]
    payload["previousReviewCalculationRunId"] = original_run_id
    payload["items"][0].update(amountKind="notified", amountKrw=FEE + 5_000, paymentMonthIndex=2)
    notified = client.post(endpoint, json=payload)
    assert notified.status_code == 200, notified.text
    assert notified.json()["summary"]["totalProjectCost"] == pytest.approx(base["summary"]["totalProjectCost"] + FEE + 5_000)
    indexed = {record["calculationRunId"]: record for record in records}
    compare = compare_cash_flow_runs(indexed[estimated.json()["calculationRunId"]], indexed[notified.json()["calculationRunId"]])
    assert next(row["delta"] for row in compare["metrics"] if row["key"] == "totalProjectCost") == pytest.approx(5_000)
    assert estimated.json()["monthlyCashFlow"][1]["cashOut"]["otherCost"] == pytest.approx(
        notified.json()["monthlyCashFlow"][1]["cashOut"]["otherCost"] + FEE)
    next_selection = indexed[notified.json()["calculationRunId"]]["inputSnapshot"]["statutoryCostSelection"]
    assert next_selection["previousReviewCalculationRunId"] == original_run_id
    item = next_selection["items"][0]
    assert item["previousAdoption"]["paymentMonthIndex"] == 1
    assert item["amountRecords"]["estimate"]["amountKrw"] == FEE
    assert item["amountRecords"]["notified"]["amountKrw"] == FEE + 5_000
    assert item["amountRecords"]["notified"]["paymentMonthIndex"] == 2

    authority = _authority
    receipt = "c" * 64
    authority.row["source_documents"].append({"archiveId": receipt, "originalFileName": "일부납부.pdf"})
    payload["previousReviewCalculationRunId"] = notified.json()["calculationRunId"]
    payload["items"][0]["paymentEvidence"] = {
        "archiveId": receipt, "location": "영수증 1쪽", "paidOn": "2025-01-02", "amountKrw": 8_000,
    }
    with_receipt = client.post(endpoint, json=payload)
    assert with_receipt.status_code == 200, with_receipt.text
    assert with_receipt.json()["summary"] == notified.json()["summary"]
    assert with_receipt.json()["monthlyCashFlow"] == notified.json()["monthlyCashFlow"]
    reloaded = client.get("/projects/p/calculation-runs/" + with_receipt.json()["calculationRunId"]).json()
    saved = reloaded["inputSnapshot"]["statutoryCostSelection"]["items"][0]
    assert saved["amountKind"] == "notified" and saved["amountKrw"] == FEE + 5_000
    assert saved["amountRecords"]["paid"] == {
        "amountKrw": 8_000, "paymentMonthIndex": None, "paidOn": "2025-01-02",
        "sourceLocator": {"archiveId": receipt, "fileName": "일부납부.pdf", "location": "영수증 1쪽"},
    }
    assert receipt in reloaded["inputSnapshot"]["inputEvidenceIds"]
    assert "paid" not in item["amountRecords"]


@pytest.mark.parametrize(("case", "expected"), [
    ("other_project_review", 404), ("base_is_not_review", 409), ("mismatched_root", 409),
    ("unbound_receipt", 422), ("future_receipt", 422), ("conflicting_paid", 422),
])
def test_reconciliation_rejects_incompatible_history_and_receipts(statutory_api, case, expected):
    _authority, client, records, base, payload = statutory_api
    endpoint = "/projects/p/statutory-cost-review/calculate"
    initial = client.post(endpoint, json=payload)
    assert initial.status_code == 200
    previous = initial.json()["calculationRunId"]
    if case == "other_project_review":
        next(row for row in records if row["calculationRunId"] == previous)["projectId"] = "other-project"
    elif case == "base_is_not_review":
        previous = base["calculationRunId"]
    elif case == "mismatched_root":
        row = next(row for row in records if row["calculationRunId"] == previous)
        row["inputSnapshot"]["statutoryCostSelection"]["baseCalculationRunId"] = "other-base"
    else:
        payload["items"][0]["paymentEvidence"] = {
            "archiveId": ("f" * 64 if case == "unbound_receipt" else ARCHIVE),
            "location": "1쪽", "paidOn": ("9999-01-01" if case == "future_receipt" else "2025-01-02"),
            "amountKrw": 1_000,
        }
        if case == "conflicting_paid":
            payload["items"][0]["amountKind"] = "paid"
    payload["previousReviewCalculationRunId"] = previous
    count = len(records)
    response = client.post(endpoint, json=payload)
    assert response.status_code == expected, response.text
    assert len(records) == count


def test_school_charge_preview_binds_project_sources_without_saving(statutory_api, monkeypatch):
    from use_cases import school_site_law_basis as law
    from test_school_site_law_basis import ChargeLawRuntime

    authority, client, saved, _base, _payload = statutory_api
    event_archive = "c" * 64
    authority.row["source_documents"].append({"archiveId": event_archive, "originalFileName": "분양공고 승인서.pdf"})
    monkeypatch.setattr(law, "build_legal_intelligence_service", lambda **kwargs: ChargeLawRuntime())
    before_project = deepcopy(authority.row)
    before_runs = deepcopy(saved)
    event = {"status": "actual", "kind": "sale_notice_approval", "eventDate": "2025-07-31",
             "archiveId": event_archive, "location": "1쪽 최초 승인일"}
    base_path = "/projects/p/statutory-cost-review"
    basis_response = client.post(f"{base_path}/school-site-law-basis", json=event)
    assert basis_response.status_code == 200, basis_response.text
    basis = basis_response.json()
    payload = {
        "event": event, "expectedBasisHash": basis["basisHash"], "chargeableSalePriceKrw": 5_000_000_125,
        "archiveId": ARCHIVE, "location": "2쪽 부과 대상 분양가", "confirmChargeableBasis": True,
    }
    endpoint = f"{base_path}/school-site-estimate"
    assert client.post(endpoint, headers={"x-test-role": "viewer"}, json=payload).status_code == 403
    assert client.post(endpoint, headers={"x-test-tenant": "tenant-b"}, json=payload).status_code == 404
    assert client.post(endpoint, json={**payload, "archiveId": "d" * 64}).status_code == 422
    assert client.post(endpoint, json={**payload, "confirmChargeableBasis": False}).status_code == 422
    assert client.post(endpoint, json={**payload, "expectedBasisHash": "e" * 64}).status_code == 409

    response = client.post(endpoint, json=payload)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    result = response.json()
    assert result["status"] == "estimated"
    assert result["estimatedAmountKrw"] == 20_000_001
    assert result["ratePerThousand"] == 4
    assert result["basis"] == basis
    assert result["basis"]["event"]["sourceLocator"]["archiveId"] == event_archive
    assert result["sourceLocator"] == {"archiveId": ARCHIVE, "fileName": "부담금 고지서.pdf", "location": "2쪽 부과 대상 분양가"}
    assert authority.row == before_project
    assert saved == before_runs


def test_school_charge_public_rule_is_analysis_only_and_revalidated(statutory_api, official_viewer, monkeypatch):
    from use_cases import school_site_law_basis as law

    authority, client, saved, _base, _payload = statutory_api
    before_project = deepcopy(authority.row)
    before_runs = deepcopy(saved)
    settings, _requests = official_viewer
    monkeypatch.setattr(law, "_school_law_edition", lambda as_of: ("edition_not_in_corpus", None))
    event = {"status": "assumed", "kind": "sale_notice_approval", "eventDate": "2025-07-31"}
    base_path = "/projects/p/statutory-cost-review"
    preview = client.post(f"{base_path}/school-site-law-basis", json=event)
    assert preview.status_code == 200, preview.text
    basis = preview.json()
    assert basis["editionStatus"] == "edition_unconfirmed"
    assert basis["edition"] is None and basis["applicability"] == "unknown"
    rule = basis["publicEstimateRule"]
    assert rule["source"] == "public_official_text" and rule["analysisOnly"]
    assert "estimateRule" not in basis["publicReference"]
    endpoint = f"{base_path}/school-site-estimate"
    payload = {
        "event": event, "expectedBasisHash": basis["basisHash"], "chargeableSalePriceKrw": 5_000_000_125,
        "archiveId": ARCHIVE, "location": "2쪽 부과 대상 분양가", "confirmChargeableBasis": True,
    }
    result = client.post(endpoint, json=payload)
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "estimated"
    assert result.json()["estimatedAmountKrw"] == 20_000_001

    settings["charge_text"] = settings["charge_text"].replace("1천분의 4", "1천분의 8")
    assert client.post(endpoint, json=payload).status_code == 409
    revised = client.post(f"{base_path}/school-site-law-basis", json=event).json()
    assert revised["basisHash"] != basis["basisHash"] and "publicEstimateRule" not in revised
    blocked = client.post(endpoint, json={**payload, "expectedBasisHash": revised["basisHash"]}).json()
    assert blocked["status"] == "provision_unverified"
    assert blocked["estimatedAmountKrw"] is None
    assert authority.row == before_project and saved == before_runs


def test_amended_school_charge_requires_explicit_transition_review_without_saving(statutory_api, official_viewer, monkeypatch):
    from use_cases import school_site_law_basis as law

    authority, client, saved, _base, _payload = statutory_api
    before_project, before_runs = deepcopy(authority.row), deepcopy(saved)
    settings, _requests = official_viewer
    monkeypatch.setattr(law, "_school_law_edition", lambda as_of: ("edition_not_in_corpus", None))
    event = {"status": "assumed", "kind": "sale_notice_approval", "eventDate": "2026-12-03"}
    base_path = "/projects/p/statutory-cost-review"
    basis = client.post(f"{base_path}/school-site-law-basis", json=event).json()
    assert basis["publicEstimateRule"]["amendmentTransition"]["path"] == "법률 제21722호 부칙 제2~4조"
    payload = {
        "event": event, "expectedBasisHash": basis["basisHash"], "chargeableSalePriceKrw": 5_000_000_125,
        "archiveId": ARCHIVE, "location": "2쪽", "confirmChargeableBasis": True,
    }
    endpoint = f"{base_path}/school-site-estimate"
    blocked = client.post(endpoint, json=payload)
    assert blocked.status_code == 200 and blocked.json()["status"] == "transition_review_required"
    assert blocked.json()["estimatedAmountKrw"] is None
    payload["confirmApplicableTransitionalRules"] = True
    estimate = client.post(endpoint, json=payload).json()
    assert estimate["estimatedAmountKrw"] == 20_000_001
    assert estimate["transitionReviewConfirmed"] is True and estimate["analysisOnly"]
    assert estimate["basis"]["applicability"] == "unknown"
    settings["amended_charge_text"] = settings["amended_charge_text"].replace("및 제5조의 개정규정은", "및 제6조의 개정규정은")
    assert client.post(endpoint, json=payload).status_code == 409
    assert authority.row == before_project and saved == before_runs

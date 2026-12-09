from copy import deepcopy

import pytest

from routers import projects
from test_cash_flow_normalized_route import normalized_cash_flow  # noqa: F401
from test_feasibility_review_authorization import analysis_authority  # noqa: F401
from test_normalized_project_events import normalized_events  # noqa: F401
from use_cases.cash_flow_comparison import compare_cash_flow_runs
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.cashflow_export_policy import evaluate_cashflow_export_policy


ENDPOINT = "/projects/p/approved-sale-price-adoption"
PRICE = "a" * 64
COLLECTION = "b" * 64
NOTICE = "c" * 64


@pytest.fixture
def approved_sale_api(normalized_cash_flow, monkeypatch):
    authority, _events, client, saved = normalized_cash_flow
    authority.row["project"]["type"] = "apartment"
    authority.row["feasibility_input"].pop("total_revenue")
    authority.row["sales_assumptions"] = {"product_mix": [
        {"type": "일반분양 84A", "asset_type": "apartment", "units": 10,
         "contractAreaPy": 31.25, "pricePerPy": 20_000_000},
        {"type": "임대 84B", "asset_type": "apartment", "units": 5,
         "contractAreaPy": 29.5, "pricePerPy": 10_000_000},
    ]}
    authority.row["schedule"]["construction_start"] = {"plannedDate": "2025-01-31", "monthIndex": 0}
    authority.row["schedule"]["completion"] = "M8"
    authority.row["source_documents"] = [
        {"archiveId": PRICE, "originalFileName": "입주자모집 승인 공고.pdf"},
        {"archiveId": COLLECTION, "originalFileName": "공급계약 수금표.pdf"},
        {"archiveId": NOTICE, "originalFileName": "학교용지부담금 고지서.pdf"},
    ]
    monkeypatch.setattr(projects, "list_deal_state_records", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(projects.PostgresCalculationRunRepository, "get_run",
                        lambda _repository, project_id, run_id: next(
                            (deepcopy(row) for row in saved
                             if row["projectId"] == project_id and row["calculationRunId"] == run_id), None),
                        raising=False)
    monkeypatch.setattr(projects.UploadArchiveRepository, "resolve_view_metadata",
                        lambda _repository, project_id, document: {"archiveId": document["archiveId"]}
                        if project_id == "p" else None)

    empty = client.get(ENDPOINT).json()
    assert empty["basisUnavailableReason"] == "no_saved_calculation"
    assert not empty["basisRuns"]
    build = client.post("/projects/p/feasibility/build-input", json={"apply": True})
    assert build.status_code == 200 and build.json()["applied"], build.text
    response = client.post("/projects/p/cash-flow/run", json={})
    assert response.status_code == 200, response.text
    base = response.json()
    offered = client.get(ENDPOINT).json()
    assert offered["basisUnavailableReason"] is None
    basis = offered["basisRuns"][0]
    assert basis["baseMonth"] == "2025-01"
    assert basis["calculationRunId"] == base["calculationRunId"]
    assert len(basis["products"]) == 1
    row = basis["products"][0]
    payload = {
        "baseCalculationRunId": basis["calculationRunId"], "expectedFinancialInputHash": basis["financialInputHash"],
        "confirmedApprovedEvidence": True,
        "products": [{
            k: row[k] for k in ("productId", "housingType", "unitCount", "contractAreaPy")
        } | {
            "approvedUnitPriceKrw": 640_000_000,
            "priceEvidence": {"archiveId": PRICE, "location": "공급금액 84A 3쪽"},
            "collectionEvidence": {"archiveId": COLLECTION, "location": "납부 예정 4쪽"},
            "collections": [
                {"monthIndex": 0, "contractKrw": 640_000_000, "interimKrw": 0, "balanceKrw": 0},
                {"monthIndex": 2, "contractKrw": 0, "interimKrw": 3_840_000_000, "balanceKrw": 0},
                {"monthIndex": 6, "contractKrw": 0, "interimKrw": 0, "balanceKrw": 1_920_000_000},
            ],
        }],
    }
    return authority, client, saved, base, payload


def test_preview_then_reopen_keeps_baseline_and_exact_collection(approved_sale_api):
    authority, client, saved, base, payload = approved_sale_api
    before_project = deepcopy(authority.row)
    baseline = next(row for row in saved if row["calculationRunId"] == base["calculationRunId"])
    before_run = deepcopy(baseline)
    stored_count = len(saved)

    preview = client.post(ENDPOINT + "/preview", json=payload)
    assert preview.status_code == 200, preview.text
    assert len(saved) == stored_count
    assert preview.headers["cache-control"] == "private, no-store"
    expected_total = 6_400_000_000 + 1_475_000_000
    result = preview.json()
    assert result["summary"]["totalRevenue"] == expected_total
    assert result["analysisOnly"] is True and result["reportEligible"] is False
    for month, stage, amount in [(0, "contract", 640_000_000), (2, "interim", 3_840_000_000),
                                  (6, "balance", 1_920_000_000)]:
        assert result["monthlyCashFlow"][month]["cashIn"]["salesCollection"][stage] == amount
    assert sum(sum(row["cashIn"]["salesCollection"].values()) for row in result["monthlyCashFlow"]) == expected_total
    assert result["monthlyCashFlow"][-1]["cashIn"]["salesCollection"]["balance"] == 1_475_000_000
    review = result["approvedSalePriceSelection"]
    assert review["baselineTotalRevenueKrw"] == 7_725_000_000
    assert review["approvedScenarioTotalRevenueKrw"] == expected_total
    assert review["changeKrw"] == 150_000_000
    assert review["reviewedBy"] == "verified-analysis-user"
    assert review["evidenceReviewStatus"] == "reviewer_confirmed"
    assert review["products"][0]["priceSourceLocator"]["fileName"] == "입주자모집 승인 공고.pdf"
    assert review["products"][0]["collectionSourceLocator"]["archiveId"] == COLLECTION

    response = client.post(ENDPOINT + "/calculate", json=payload)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["approvedSalePriceSelection"] == review
    assert receipt["summary"] == result["summary"]
    reloaded = client.get(f"/projects/p/calculation-runs/{receipt['calculationRunId']}").json()
    snapshot = reloaded["inputSnapshot"]
    assert snapshot["approvedSalePriceSelection"] == review
    assert snapshot["programRevenueBasis"] == before_run["inputSnapshot"]["programRevenueBasis"]
    assert snapshot["productMix"][1] == before_run["inputSnapshot"]["productMix"][1]
    assert "pricePerPy" not in snapshot["productMix"][0]
    assert snapshot["productMix"][0]["collectionSteps"][1]["monthlyCollectionAmounts"][2] == 3_840_000_000
    assert snapshot["inputEvidenceIds"] == [PRICE, COLLECTION]
    assert snapshot.pop("financialInputHash") == financial_input_hash(snapshot) == receipt["financialInputHash"]
    assert authority.row == before_project and baseline == before_run
    comparison = compare_cash_flow_runs(before_run, client.get(f"/projects/p/calculation-runs/{receipt['calculationRunId']}").json())
    assert comparison["status"] == "ready"
    assert any(row["label"] == "승인 분양가·월별 수금 검토" for row in comparison["inputChanges"])
    assert next(row for row in comparison["metrics"] if row["key"] == "totalRevenue")["delta"] == 150_000_000

    before_replay = len(saved)
    denied = client.post("/projects/p/cash-flow/run", json=snapshot)
    assert denied.status_code == 400 and len(saved) == before_replay


def test_notice_can_extend_approved_receivables_without_disturbing_them(approved_sale_api):
    authority, client, saved, _base, payload = approved_sale_api
    existing = deepcopy(authority.row)
    approval = client.post(ENDPOINT + "/calculate", json=payload)
    assert approval.status_code == 200, approval.text
    sale = approval.json()
    payment = client.post("/projects/p/statutory-cost-review/calculate", json={
        "baseCalculationRunId": sale["calculationRunId"], "expectedFinancialInputHash": sale["financialInputHash"],
        "items": [{"key": "school_site_charge", "inclusion": "additional", "amountKind": "notified", "amountKrw": 25_000,
                   "archiveId": NOTICE, "location": "고지서 2쪽", "reason": "기준 비용에 포함되지 않은 고지서",
                   "noticeDates": {"issuedOn": "2025-01-30", "dueOn": "2025-03-01"}}],
    })
    assert payment.status_code == 200, payment.text
    charged = payment.json()
    assert charged["summary"]["totalRevenue"] == sale["summary"]["totalRevenue"]
    for index, (before, after) in enumerate(zip(sale["monthlyCashFlow"], charged["monthlyCashFlow"], strict=True)):
        assert before["cashIn"]["salesCollection"] == after["cashIn"]["salesCollection"]
        assert after["cashOut"]["otherCost"] == pytest.approx(before["cashOut"]["otherCost"] + (25_000 if index == 2 else 0))
    saved_run = next(row for row in saved if row["calculationRunId"] == charged["calculationRunId"])
    assert saved_run["inputSnapshot"]["approvedSalePriceSelection"] == sale["approvedSalePriceSelection"]
    assert saved_run["inputSnapshot"]["statutoryCostSelection"]["items"][0]["paymentMonthIndex"] == 2
    assert authority.row == existing


@pytest.mark.parametrize(("patch", "code"), [
    ({"confirmation": False}, 422), ({"hash": "d" * 64}, 409), ({"run": "foreign-run"}, 404),
    ({"units": 11}, 409), ({"area": 31.50}, 409), ({"housing_type": "84B"}, 409),
    ({"document": "d" * 64}, 422), ({"total": 639_999_999}, 422), ({"month": 600}, 422),
])
def test_adoption_rejects_bad_authority_totals_and_scope(approved_sale_api, patch, code):
    _authority, client, saved, _base, payload = approved_sale_api
    before = len(saved)
    product = payload["products"][0]
    if "units" in patch:
        product["unitCount"] = patch["units"]
        product["collections"][2]["balanceKrw"] += product["approvedUnitPriceKrw"]
    if "area" in patch:
        product["contractAreaPy"] = patch["area"]
    if "housing_type" in patch:
        product["housingType"] = patch["housing_type"]
    if "document" in patch:
        product["priceEvidence"]["archiveId"] = patch["document"]
    if "total" in patch:
        product["collections"][0]["contractKrw"] = patch["total"]
    if "month" in patch:
        product["collections"][2]["monthIndex"] = patch["month"]
    for key, field in (("confirmation", "confirmedApprovedEvidence"), ("hash", "expectedFinancialInputHash"),
                       ("run", "baseCalculationRunId")):
        if key in patch:
            payload[field] = patch[key]
    result = client.post(ENDPOINT + "/calculate", json=payload)
    assert result.status_code == code, result.text
    assert len(saved) == before


def test_review_permission_and_report_policy_stay_separate(approved_sale_api):
    _authority, client, saved, _base, payload = approved_sale_api
    before = len(saved)
    assert client.post(ENDPOINT + "/calculate", json=payload, headers={"x-test-role": "viewer"}).status_code == 403
    assert client.post(ENDPOINT + "/calculate", json=payload, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    assert len(saved) == before
    response = client.post(ENDPOINT + "/calculate", json=payload)
    assert response.status_code == 200, response.text
    anchor = next(row for row in saved if row["calculationRunId"] == response.json()["calculationRunId"])
    # Even an independently passed gate and result bit cannot promote the saved review.
    record = deepcopy(anchor)
    record["resultSnapshot"]["reportEligible"] = True
    evaluation = evaluate_cashflow_export_policy({"cash_flow_engine": record}, "approved", lambda: {"pass": True})
    assert not evaluation["downloadEligible"]
    assert evaluation["failureCodes"] == ["cashflow_approved_sale_price_review_only"]
    assert evaluate_cashflow_export_policy({"cash_flow_engine": record}, "draft", lambda: {"pass": True})["downloadEligible"]

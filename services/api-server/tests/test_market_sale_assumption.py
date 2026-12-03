from copy import deepcopy

from routers import projects

from test_approved_sale_price_adoption import (  # noqa: F401
    COLLECTION,
    NOTICE,
    PRICE,
    analysis_authority,
    approved_sale_api,
    normalized_cash_flow,
    normalized_events,
)
from use_cases.cash_flow_comparison import compare_cash_flow_runs
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.cashflow_export_policy import evaluate_cashflow_export_policy


ENDPOINT = "/projects/p/market-sale-assumption"


def _comparable(index, **overrides):
    record = {
        "recordKey": f"case-{index}", "evidenceType": "sale_comparable", "reviewStatus": "approved",
        "reviewedAt": "2025-01-07T10:00:00Z", "reviewedBy": "verified-reviewer",
        "comparableCategory": "presale", "priceType": "official_presale_offer",
        "name": f"비교단지 {index}", "productType": "apartment", "areaBasis": "contract",
        "contractAreaPy": 31.25, "pricePerPy": 20_000_000 + index,
        "distanceM": 500 + index, "baseDate": "2025-01-01", "priceIncludesVat": True,
        "includedItems": ["기본형"], "archiveId": PRICE, "sourceLocator": {"pageNumber": index},
    }
    return {**record, **overrides}


def _patch_market(monkeypatch, records):
    monkeypatch.setattr(projects, "list_market_evidence_use_case", lambda _repo, _id: records)
    monkeypatch.setattr(projects, "market_evidence_repository", lambda: object())
    monkeypatch.setattr(projects, "parser_v2_record_store", lambda: object())
    monkeypatch.setattr(projects, "resolve_stored_permit_documents", lambda *_args: [])


def _preview_payload():
    return {
        "plannedRecruitmentDate": "2025-02-08", "housingType": "일반분양 84A", "unitCount": 10,
        "contractAreaPy": 31.25, "comparableKind": "official_presale_offer",
        "priceIncludesVat": True, "includedItems": ["기본형"],
    }


def _calculate_payload(payload, preview, baseline_input):
    return {
        **payload, "baseCalculationRunId": baseline_input["baseCalculationRunId"],
        "expectedFinancialInputHash": baseline_input["expectedFinancialInputHash"],
        "productId": baseline_input["products"][0]["productId"], "expectedMarketBasisHash": preview["marketBasisHash"],
        "collections": [
            {"monthIndex": 1, "contractBps": 1001, "interimBps": 0, "balanceBps": 0},
            {"monthIndex": 3, "contractBps": 0, "interimBps": 5999, "balanceBps": 0},
            {"monthIndex": 6, "contractBps": 0, "interimBps": 0, "balanceBps": 3000},
        ],
    }


def test_market_preview_without_cash_flow_is_project_scoped_and_separates_ineligible_cases(
    normalized_cash_flow, monkeypatch,
):
    authority, _events, client, saved = normalized_cash_flow
    authority.row["source_documents"] = [{"archiveId": PRICE, "originalFileName": "비교 공고.pdf"}]
    monkeypatch.setattr(projects.UploadArchiveRepository, "resolve_view_metadata",
                        lambda _repo, _id, document: {"archiveId": document["archiveId"]})
    records = [_comparable(1), _comparable(2),
               _comparable(3, areaBasis="supply", supplyAreaPy=31.25),
               _comparable(4, reviewStatus="pending_review"),
               _comparable(5, priceType="presale_contract"),
               _comparable(6, priceIncludesVat=False),
               _comparable(7, distanceM=9000),
               _comparable(8, baseDate="2025-02-09"),
               _comparable(9, archiveId="d" * 64),
               _comparable(10, factOrigin="auto_supplement")]
    _patch_market(monkeypatch, records)
    payload = _preview_payload()

    response = client.post(ENDPOINT + "/preview", json=payload, headers={"x-test-role": "viewer"})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    preview = response.json()
    assert preview["status"] == "insufficient_comparables"
    assert preview["unitPriceKrw"] is None and preview["marketBasisHash"] is None
    assert preview["comparableBasis"]["count"] == 2
    assert preview["recruitmentReadiness"]["scenario"]["assumedRecruitmentDate"] == payload["plannedRecruitmentDate"]
    assert not preview["recruitmentReadiness"]["decisionEligible"]
    assert client.post(ENDPOINT + "/preview", json=payload, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    assert not saved


def test_saved_market_assumption_reopens_exact_revenue_and_preserves_source_and_cost_follow_on(
    approved_sale_api, monkeypatch,
):
    authority, client, saved, base, baseline_input = approved_sale_api
    original_project = deepcopy(authority.row)
    baseline = next(row for row in saved if row["calculationRunId"] == base["calculationRunId"])
    original_run = deepcopy(baseline)
    _patch_market(monkeypatch, [_comparable(1), _comparable(2), _comparable(3)])
    preview_payload = _preview_payload()
    preview = client.post(ENDPOINT + "/preview", json=preview_payload).json()
    assert preview["status"] == "comparable_basis_available", preview
    assert preview["unitPriceKrw"] == 625_000_063
    assert preview["grossSaleRevenueKrw"] == 6_250_000_630
    assert {item["sourceLocator"]["pageNumber"] for item in preview["comparableBasis"]["cases"]} == {1, 2, 3}
    payload = _calculate_payload(preview_payload, preview, baseline_input)
    assert client.post(ENDPOINT + "/calculate", json=payload, headers={"x-test-role": "viewer"}).status_code == 403

    response = client.post(ENDPOINT + "/calculate", json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["analysisOnly"] is True and result["reportEligible"] is False
    assert result["marketSaleAssumption"]["recruitmentReadiness"] == preview["recruitmentReadiness"]
    assert result["marketSaleAssumption"]["marketBasisHash"] == preview["marketBasisHash"]
    assert result["marketSaleAssumption"]["plannedRecruitmentMonthIndex"] == 1
    assert result["summary"]["totalRevenue"] == 7_725_000_630
    assert sum(sum(row["cashIn"]["salesCollection"].values()) for row in result["monthlyCashFlow"]) == 7_725_000_630
    assert sum(result["monthlyCashFlow"][0]["cashIn"]["salesCollection"].values()) == 0
    assert result["monthlyCashFlow"][-1]["cashIn"]["salesCollection"]["balance"] == 1_475_000_000
    assert result["monthlyCashFlow"][6]["cashIn"]["salesCollection"]["balance"] == 1_875_000_189
    reloaded = client.get(f"/projects/p/calculation-runs/{result['calculationRunId']}").json()
    snapshot = deepcopy(reloaded["inputSnapshot"])
    assert snapshot["marketSaleAssumption"] == result["marketSaleAssumption"]
    assert snapshot["productMix"][1] == original_run["inputSnapshot"]["productMix"][1]
    assert snapshot["inputEvidenceIds"] == [PRICE]
    assert snapshot.pop("financialInputHash") == financial_input_hash(snapshot) == result["financialInputHash"]
    assert "approvedSalePriceSelection" not in snapshot
    assert authority.row == original_project and baseline == original_run

    comparison = compare_cash_flow_runs(original_run, reloaded)
    assert comparison["status"] == "ready"
    assert any(row["label"] == "시장 사례 기반 분양일·가격·수금 가정" for row in comparison["inputChanges"])
    assert next(row for row in comparison["metrics"] if row["key"] == "totalRevenue")["delta"] == 630

    assert client.post("/projects/p/cash-flow/run", json=snapshot).status_code == 400
    reloaded["resultSnapshot"]["reportEligible"] = True
    outcome = evaluate_cashflow_export_policy({"cash_flow_engine": reloaded}, "approved", lambda: {"pass": True})
    assert not outcome["downloadEligible"]
    assert outcome["failureCodes"] == ["cashflow_market_sale_assumption_review_only"]

    fee = client.post("/projects/p/statutory-cost-review/calculate", json={
        "baseCalculationRunId": result["calculationRunId"], "expectedFinancialInputHash": result["financialInputHash"],
        "items": [{"key": "school_site_charge", "inclusion": "additional", "amountKind": "notified", "amountKrw": 25_000,
                   "archiveId": NOTICE, "location": "고지서 2쪽", "reason": "기준 비용에 포함되지 않은 고지서",
                   "noticeDates": {"issuedOn": "2025-01-30", "dueOn": "2025-03-01"}}],
    })
    assert fee.status_code == 200, fee.text
    extended = next(row for row in saved if row["calculationRunId"] == fee.json()["calculationRunId"])
    assert extended["inputSnapshot"]["marketSaleAssumption"] == result["marketSaleAssumption"]
    assert extended["inputSnapshot"]["statutoryCostSelection"]["items"][0]["paymentMonthIndex"] == 2
    assert extended["resultSnapshot"]["summary"]["totalRevenue"] == result["summary"]["totalRevenue"]


def test_invalid_market_timing_price_basis_and_stale_reviews_cannot_save(approved_sale_api, monkeypatch):
    _authority, client, saved, _base, baseline_input = approved_sale_api
    cases = [_comparable(1), _comparable(2), _comparable(3)]
    _patch_market(monkeypatch, cases)
    preview_payload = _preview_payload()
    preview = client.post(ENDPOINT + "/preview", json=preview_payload).json()
    payload = _calculate_payload(preview_payload, preview, baseline_input)
    initial = len(saved)
    assert client.post(ENDPOINT + "/calculate", json={**payload, "expectedFinancialInputHash": "b" * 64}).status_code == 409
    assert client.post(ENDPOINT + "/calculate", json={**payload, "productId": "other"}).status_code == 409
    earlier = deepcopy(payload)
    earlier["collections"][0]["monthIndex"] = 0
    assert client.post(ENDPOINT + "/calculate", json=earlier).status_code == 422
    cases.append(_comparable(1, reviewedAt="2025-01-08T10:00:00Z", reviewStatus="rejected"))
    assert client.post(ENDPOINT + "/calculate", json=payload).status_code == 409
    assert len(saved) == initial

def test_verified_recruitment_notice_or_later_start_blocks_market_scenario_save(approved_sale_api, monkeypatch):
    _authority, client, saved, _base, baseline_input = approved_sale_api
    _patch_market(monkeypatch, [_comparable(1), _comparable(2), _comparable(3)])
    legal_documents = []

    def legal_fact(field, value):
        return {
            "verificationStatus": "human_reviewed", "evidenceStage": "approved",
            "snapshotId": "permit-snapshot", "candidateId": field, "reviewDecisionId": "reviewed-permit",
            "sourceLocator": {"sourceDocumentId": COLLECTION, "contentHash": COLLECTION, "pageNumber": 1},
            "recruitmentEvidence": {"fieldKey": f"legal.recruitment.{field}", "value": value},
        }

    monkeypatch.setattr(projects, "resolve_stored_permit_documents", lambda *_args: legal_documents)
    preview_payload = _preview_payload()
    before = len(saved)
    legal_documents.extend([
        legal_fact("route", "ordinary_concurrent"),
        legal_fact("start_confirmed_date", "2025-03-01"),
    ])
    preview = client.post(ENDPOINT + "/preview", json=preview_payload).json()
    assert preview["recruitmentReadiness"]["scenario"]["beforeDocumentedStart"] is True
    assert preview["calculationBlockReason"] == "planned_recruitment_before_documented_prerequisite"
    payload = _calculate_payload(preview_payload, preview, baseline_input)
    assert client.post(ENDPOINT + "/calculate", json=payload).status_code == 409

    legal_documents.append(legal_fact("notice_date", "2025-03-15"))
    preview = client.post(ENDPOINT + "/preview", json=preview_payload).json()
    assert preview["calculationBlockReason"] == "documented_recruitment_schedule_available"
    assert client.post(ENDPOINT + "/calculate", json=payload).status_code == 409
    assert len(saved) == before

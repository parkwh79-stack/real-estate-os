from datetime import date

from fastapi.testclient import TestClient
import pytest

from agents.market_evidence_agent import MarketEvidenceAgent
from agents.market_price_benchmark import analyze_price_benchmark
from agents.market_product_depth_agent import MarketProductDepthAgent
from agents.pod_ai_reviewer_agent import _market_product_findings
from db.repositories.market_evidence_repository import MarketEvidenceRepository
from main import app
from routers import projects
from use_cases import market_product_depth
from use_cases.evidence_review import review_market_evidence_use_case


def _isolate(tmp_path, monkeypatch, name):
    monkeypatch.setenv("REALYTICS_SQLITE_FILE", str(tmp_path / name))
    monkeypatch.setenv("REALYTICS_STORAGE_BACKEND", "sqlite")
    monkeypatch.setattr(projects, "persist_state", lambda: None)


def _project_with_sources():
    return {
        "project": {"name": "시장성 QA", "type": "apartment"},
        "source_documents": [
            {"documentType": "사업계획서", "originalFileName": "본리동_사업계획서.pdf", "dataProvider": "developer"},
            {"documentType": "매각제안서", "originalFileName": "매각주관사_분양대행_제안.pdf", "dataProvider": "sales_agent"},
        ],
        "documentParsedMarketFacts": {"proposedPricePerPy": 70_000_000, "dataProvider": "developer"},
        "market": {
            "transactionComparables": [
                {"source": "molit_rtms", "sourceType": "public_api", "pricePerPy": 60_000_000, "address": "인근 A"},
                {"source": "molit_rtms", "sourceType": "public_api", "pricePerPy": 62_000_000, "address": "인근 B"},
            ],
        },
        "product_mix": [{"productType": "apartment", "pricePerPy": 70_000_000}],
    }


def test_provider_classification_developer_and_sales_agent():
    depth = MarketProductDepthAgent().analyze(_project_with_sources(), {}, options={"podAiReviewMode": "deterministic"})
    prov = depth["sourceProvenance"]
    assert prov["developerProvided"] == 1
    assert prov["salesAgentProvided"] == 1
    assert prov["publicData"] >= 2  # 국토부 실거래가 2건
    assert "developer" in prov["byProvider"] and prov["byProvider"]["developer"]["label"] == "시행사 제공 자료"


def test_unmatched_public_median_is_context_without_a_proposal_delta():
    depth = MarketProductDepthAgent().analyze(_project_with_sources(), {}, options={"podAiReviewMode": "deterministic"})
    comparison = depth["providerComparison"]
    assert comparison["publicMedianPerPy"] == 61_000_000  # median(60M, 62M)
    dev = next(r for r in comparison["rows"] if r["provider"] == "developer")
    assert dev["status"] == "submitted"
    assert dev["deltaVsPublicMedian"] is None
    assert depth["priceBenchmark"]["status"] == "proposal_basis_required"
    assert all(score["grade"] == "N/A" for score in depth["productMarketabilityScores"])


def test_absorption_model_uses_benchmark_when_no_forecast():
    depth = MarketProductDepthAgent().analyze(
        {"project": {"type": "apartment"}, "architectural_plan": {"total_units": 100}}, {},
        options={"podAiReviewMode": "deterministic", "allowPlanningBenchmark": True},
    )
    ab = depth["absorptionModel"]
    assert ab["rateBasis"] == "planning_benchmark"
    assert ab["status"] == "planning_only"
    assert ab["monthlyAbsorptionRate"] == 0.06
    assert ab["estimatedMonthsToSellout"]
    assert ab["curve"] and ab["curve"][-1]["cumulativeRate"] <= 1.0


def test_three_percent_absorption_reaches_sellout_in_month_34():
    result = MarketProductDepthAgent()._absorption_model(
        {"project": {"type": "commercial"}, "architectural_plan": {"total_units": 100}}, {}, allow_benchmark=True
    )
    assert result["estimatedMonthsToSellout"] == 34
    assert result["curve"][-1] == {"month": 34, "cumulativeRate": 1.0}


@pytest.mark.parametrize("rate", [-0.1, 1.1, float("inf"), float("nan"), "bad"])
def test_invalid_explicit_absorption_is_not_replaced_with_benchmark(rate):
    result = MarketProductDepthAgent()._absorption_model({}, {"absorptionForecast": {"monthlyAbsorptionRate": rate}})
    assert result["status"] == "invalid_input"
    assert result["estimatedMonthsToSellout"] is None
    assert result["curve"] == []


def test_zero_absorption_has_no_sellout():
    result = MarketProductDepthAgent()._absorption_model({}, {"absorptionForecast": {"monthlyAbsorptionRate": 0}})
    assert result["monthlyAbsorptionRate"] == 0
    assert result["estimatedMonthsToSellout"] is None


def test_ai_next_actions_deterministic_mode_lists_gaps():
    # No sales agent + no public data → deterministic next actions flag both.
    thin = {"project": {"name": "Thin", "type": "apartment"}}
    depth = MarketProductDepthAgent().analyze(thin, {}, options={"podAiReviewMode": "deterministic"})
    na = depth["aiRecommendedNextActions"]
    assert na["mode"] == "deterministic"
    actions_text = " ".join(a["action"] for a in na["actions"])
    assert "매각 주관사" in actions_text
    assert "실거래가" in actions_text


def test_market_findings_flag_missing_sales_agent_and_overvaluation():
    artifact = {
        "marketProductDepth": {
            "sourceProvenance": {"salesAgentProvided": 0, "developerProvided": 1, "publicData": 2},
            "providerComparison": {"rows": [{"provider": "developer", "label": "시행사 제공 자료", "deltaVsPublicMedian": 0.2}]},
        },
    }
    findings = _market_product_findings(artifact, "art-market", {}, {})
    msgs = " ".join(f["message"] for f in findings)
    assert "매각 주관사" in msgs
    assert "고평가" in msgs


def test_market_product_depth_endpoint(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch, "market-depth.sqlite3")
    client = TestClient(app)
    project_data = _project_with_sources()
    source_documents = project_data.pop("source_documents")
    project_id = client.post("/projects/", json=project_data).json()["project"]["id"]
    for index, source_document in enumerate(source_documents):
        projects.source_document_repository().save_upload_metadata(
            project_id,
            {**source_document, "archiveId": f"market-depth-fixture-{index}"},
        )
    res = client.post(
        f"/projects/{project_id}/market-product-depth/analyze",
        json={"options": {"podAiReviewMode": "deterministic"}},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["schemaVersion"] == "realytics-market-product-depth-v1"
    assert body["sourceProvenance"]["salesAgentProvided"] >= 1
    client.delete(f"/projects/{project_id}")



def test_unattributed_archive_is_visible_without_fake_forecast_or_public_anchor():
    depth = MarketProductDepthAgent().analyze(
        {
            "project": {"type": "apartment"},
            "architectural_plan": {"total_units": 100},
            "source_documents": [{"archiveId": "doc-1", "originalFileName": "매각주관사_제안서.pdf"}],
            "documentParsedMarketFacts": {"proposedPricePerPy": 70_000_000},
            "market": {"transactionComparables": [{"sourceType": "public_api", "pricePerPy": 62_000_000}]},
            "marketabilityAnalysis": {"absorptionForecast": {"monthlyAbsorptionRate": 0.05}},
        },
        {},
        options={"podAiReviewMode": "deterministic"},
    )
    provenance = depth["sourceProvenance"]
    assert provenance["archivedDocumentCount"] == 1
    assert provenance["byProvider"]["unspecified"]["items"][0]["archiveId"] == "doc-1"
    assert provenance["salesAgentProvided"] == provenance["publicData"] == 0
    assert depth["providerComparison"]["publicMedianPerPy"] is None
    assert all(row["proposedPricePerPy"] is None for row in depth["providerComparison"]["rows"])
    assert depth["absorptionModel"]["status"] == "insufficient_data"
    assert depth["absorptionModel"]["monthlyAbsorptionRate"] is None
    assert depth["absorptionModel"]["estimatedMonthsToSellout"] is None


def test_price_requires_located_review_and_named_archived_provider():
    proposed = {
        "canonicalField": "market.proposedPricePerPy",
        "normalizedValue": 70_000_000,
        "sourceDocument": {"archiveId": "doc-1"},
        "sourceLocator": {"page": 3},
        "locatorStatus": "located",
        "validationStatus": "pod_validated",
    }
    project = {
        "source_documents": [{"archiveId": "doc-1", "dataProvider": "developer"}],
        "parsedFacts": [
            proposed,
            {**proposed, "normalizedValue": 60_000_000, "validationStatus": "unverified"},
            {**proposed, "normalizedValue": 50_000_000, "sourceDocument": {"archiveId": "other-project"}},
        ],
    }
    agent = MarketProductDepthAgent()
    assert agent._provider_proposed_prices(project) == {"developer": 70_000_000, "sales_agent": None}
    project["parsedFacts"].append({**proposed, "normalizedValue": 80_000_000})
    assert agent._provider_proposed_prices(project) == {"developer": None, "sales_agent": None}


def test_display_lookup_requires_one_resolved_district_and_known_asset(monkeypatch):
    class DisplayConnector:
        def configured(self):
            return True

        def fetch(self, **options):
            calls.append(options)
            return [
                {"dealKind": "trade", "pricePerPy": 60_000_000, "address": "test 1"},
                {"dealKind": "trade", "pricePerPy": 64_000_000, "address": "test 2"},
            ], {"status": "ok"}

    calls = []
    monkeypatch.setattr(market_product_depth, "molit_display_connector", DisplayConnector)
    monkeypatch.setattr(market_product_depth, "recent_deal_yms", lambda n: ["202609"])
    parcel = {"pnu": "1111010100100010000"}
    project = {"project": {"type": "apartment"}, "land": parcel}
    result = market_product_depth.project_market_public_lookup(project)
    assert result == {
        "status": "available", "count": 2, "sourceName": "국토교통부 실거래가",
        "lawdCd": "11110", "assetType": "apartment", "month": "202609", "medianPerPy": 62_000_000,
    }
    assert calls == [{"lawd_cd": "11110", "deal_ym": "202609", "asset_type": "apartment", "deal_kind": "trade", "num_rows": 30}]

    monkeypatch.setattr(market_product_depth, "canonical_project_parcel_rows", lambda source: [
        parcel, {"pnu": "1114010100100010000"},
    ])
    assert market_product_depth.project_market_public_lookup(project)["status"] == "needs_input"
    assert len(calls) == 1


def test_marketability_live_lookup_remains_separate_and_rejects_save(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch, "market-display.sqlite3")
    calls = []

    def lookup(project):
        calls.append(project["project"]["id"])
        return {"status": "available", "count": 1, "sourceName": "official", "medianPerPy": 62_000_000}

    monkeypatch.setattr(market_product_depth, "project_market_public_lookup", lookup)
    client = TestClient(app)
    created = client.post("/projects/", json={"project": {"name": "market read", "type": "apartment"}})
    project_id = created.json()["project"]["id"]
    path = f"/projects/{project_id}/marketability/analyze"
    baseline = client.post(path, json={})
    before = client.get(f"/projects/{project_id}").json()
    live = client.post(path, params={"live_comparables": True}, json={})
    assert live.status_code == 200
    assert live.json()["publicLookup"]["medianPerPy"] == 62_000_000
    assert {key: value for key, value in live.json().items() if key != "publicLookup"} == baseline.json()
    rejected = client.post(path, params={"live_comparables": True}, json={"persist": True})
    assert rejected.status_code == 400
    assert client.get(f"/projects/{project_id}").json() == before
    assert calls == [project_id]
    client.delete(f"/projects/{project_id}")



def test_bucket_type_does_not_identify_a_public_or_partner_provider():
    depth = MarketProductDepthAgent().analyze(
        {"market": {
            "transactionComparables": [{"sourceType": "public_api", "pricePerPy": 50_000_000}],
            "listingComparables": [{"sourceType": "partner_api", "pricePerPy": 55_000_000}],
        }},
        {},
        options={"podAiReviewMode": "deterministic"},
    )
    assert depth["sourceProvenance"]["publicData"] == 0
    assert depth["sourceProvenance"]["partnerProvided"] == 0
    assert depth["sourceProvenance"]["unspecified"] == 2


def _reviewed_price_case(name, *, price=50_000_000, category="presale", price_type="presale_contract", **extra):
    return {
        "evidenceType": "sale_comparable",
        "reviewStatus": "approved",
        "reviewedAt": "2026-12-02T12:00:00+00:00",
        "reviewedBy": "reviewer",
        "recordKey": f"run:{name}",
        "sourceName": "보관된 확인 자료",
        "sourceDocument": {"archiveId": "verified-price-document"},
        "sourceLocator": {"pageNumber": 3},
        "baseDate": "2026-10-02",
        "comparableCategory": category,
        "extractedFields": {
            "name": name, "productType": "apartment", "distanceM": 550,
            "pricePerPy": price, "areaSqm": 112, "areaBasis": "supply",
            "priceType": price_type, **extra,
        },
    }


def _proposal_case(**extra):
    return {
        "project": {"type": "apartment"},
        "source_documents": [{"archiveId": "verified-price-document"}],
        "product_mix": [{
            "name": "84㎡ 일반분양", "dataProvider": "developer", "pricePerPy": 60_000_000,
            "areaSqm": 112, "areaBasis": "supply", "baseDate": "2026-11-20", **extra,
        }],
    }


def test_benchmark_keeps_contracts_notices_and_resales_in_separate_comparable_sets():
    prices = [
        *(_reviewed_price_case(f"분양 {index}", price=price)
          for index, price in enumerate((47_000_000, 50_000_000, 53_000_000))),
        *(_reviewed_price_case(f"공고 {index}", price=price, price_type="official_presale_offer")
          for index, price in enumerate((61_000_000, 63_000_000, 65_000_000))),
        *(_reviewed_price_case(f"매매 {index}", price=price, category="transaction", dealKind="trade")
          for index, price in enumerate((41_000_000, 45_000_000, 49_000_000))),
    ]
    result = analyze_price_benchmark(_proposal_case(), reviewed_market_evidence=prices, as_of=date(2026, 12, 3))
    assert result["status"] == "available"
    subject, = result["subjects"]
    assert subject["presales"]["count"] == subject["presaleOffers"]["count"] == subject["transactions"]["count"] == 3
    assert subject["presales"]["medianPerPy"] == 50_000_000
    assert subject["presales"]["deltaPct"] == 0.2
    assert subject["presaleOffers"]["medianPerPy"] == 63_000_000
    assert subject["transactions"]["medianPerPy"] == 45_000_000
    assert subject["presales"]["cases"][0]["sourceLocator"] == {
        "archiveId": "verified-price-document", "pageNumber": 3, "row": None,
    }


def test_benchmark_never_qualifies_project_claims_or_stale_and_mismatched_evidence():
    project = _proposal_case(priceIncludesVat=True, includedItems=["발코니 확장"])
    project["market"] = {"presaleComparables": [_reviewed_price_case("project claim")["extractedFields"]]}
    good = _reviewed_price_case("분양1", priceIncludesVat=True, includedItems=["발코니 확장"])
    prices = [
        good,
        {**good, "recordKey": "run2:sample"},  # same case does not double count
        _reviewed_price_case("옵션 누락", priceIncludesVat=True),
        _reviewed_price_case("VAT 제외", priceIncludesVat=False, includedItems=["발코니 확장"]),
        _reviewed_price_case("오피스텔", productType="officetel", priceIncludesVat=True, includedItems=["발코니 확장"]),
        _reviewed_price_case("전용면적", areaBasis="exclusive", priceIncludesVat=True, includedItems=["발코니 확장"]),
        _reviewed_price_case("대형평형", areaSqm=220, priceIncludesVat=True, includedItems=["발코니 확장"]),
        _reviewed_price_case("경계 밖", distanceM=1000.1, priceIncludesVat=True, includedItems=["발코니 확장"]),
        _reviewed_price_case("미분류 가격", price_type="asking", priceIncludesVat=True, includedItems=["발코니 확장"]),
        _reviewed_price_case("취소 신고", category="transaction", dealKind="trade", cancelled=True,
                             priceIncludesVat=True, includedItems=["발코니 확장"]),
        {**_reviewed_price_case("과거", priceIncludesVat=True, includedItems=["발코니 확장"]), "baseDate": "2020-09-30"},
        {**_reviewed_price_case("미래", priceIncludesVat=True, includedItems=["발코니 확장"]), "baseDate": "2026-12-04"},
        {**_reviewed_price_case("다른 사업장", priceIncludesVat=True, includedItems=["발코니 확장"]),
         "sourceDocument": {"archiveId": "other-project"}},
        {**_reviewed_price_case("저장 후보", priceIncludesVat=True, includedItems=["발코니 확장"]),
         "reviewStatus": "auto_validated"},
    ]
    subject, = analyze_price_benchmark(project, reviewed_market_evidence=prices, as_of=date(2026, 12, 3))["subjects"]
    assert subject["status"] == "insufficient_data"
    assert subject["presales"]["count"] == 1
    assert subject["presales"]["medianPerPy"] is None
    assert subject["presales"]["deltaPct"] is None
    rejected = {**good, "reviewStatus": "rejected", "reviewedAt": "2026-12-03T08:00:00+00:00"}
    after_review, = analyze_price_benchmark(
        project, reviewed_market_evidence=[*prices, rejected], as_of=date(2026, 12, 3),
    )["subjects"]
    assert after_review["presales"]["count"] == 0


def test_persisted_market_review_keeps_location_price_type_and_basis_for_same_source():
    case = _reviewed_price_case("공고 84A", price_type="official_presale_offer", priceIncludesVat=False, includedItems=[])
    project = _proposal_case(priceIncludesVat=False, includedItems=[])
    base_checks = MarketEvidenceAgent().review(project)["pricingChecks"]
    project["market"] = {
        "comparableDrafts": {"market-draft-1": {
            **case["extractedFields"],
            "comparableCategory": "presale",
            "sourceDocument": case["sourceDocument"],
            "sourceLocator": {"sheetName": "공급금액", "cellReference": "K12"},
            "baseDate": case["baseDate"],
            "distanceM": 0,
        }},
    }
    evidence_review = MarketEvidenceAgent().review(project)
    assert evidence_review["pricingChecks"] == base_checks
    repo = MarketEvidenceRepository({}, lambda: None)
    repo.add_from_run("3", {"run_id": "run", "artifacts": {"marketEvidenceReview": evidence_review}})
    record, = (row for row in repo.values("3") if row["evidenceType"] == "sale_comparable")
    assert record["sourceLocator"]["cellReference"] == "K12"
    assert record["extractedFields"]["distanceM"] == 0
    assert record["extractedFields"]["priceType"] == "official_presale_offer"
    pending, = analyze_price_benchmark(project, reviewed_market_evidence=repo.values("3"), as_of=date(2026, 12, 3))["subjects"]
    assert pending["presaleOffers"]["count"] == 0
    review_market_evidence_use_case(repo, {
        "record_key": record["recordKey"], "review_status": "approved", "reviewed_by": "reviewer",
    }, "2026-12-02T12:00:00+00:00", "3")
    reviewed, = analyze_price_benchmark(project, reviewed_market_evidence=repo.values("3"), as_of=date(2026, 12, 3))["subjects"]
    assert reviewed["presaleOffers"]["count"] == 1
    assert reviewed["presales"]["count"] == 0
    assert reviewed["presaleOffers"]["cases"][0]["sourceLocator"]["sheetName"] == "공급금액"
    assert reviewed["presaleOffers"]["medianPerPy"] is None


def test_project_put_keeps_distinct_drafts_and_retry_does_not_duplicate(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch, "market-comparable-drafts.sqlite3")
    client = TestClient(app)
    created = client.post("/projects/", json={"project": {"type": "apartment", "name": "시장 후보 검증"}})
    project_id = created.json()["project"]["id"]
    path = f"/projects/{project_id}"
    entry = {"name": "비교사례", "comparableCategory": "presale", "priceType": "presale_contract"}
    for draft_id in ("market-draft:one", "market-draft:two", "market-draft:one"):
        response = client.put(path, json={"market": {"comparableDrafts": {draft_id: entry}}})
        assert response.status_code == 200
    reopened = client.get(path).json()
    assert reopened["market"]["comparableDrafts"] == {
        "market-draft:one": entry, "market-draft:two": entry,
    }
    assert client.get(path + "/market-evidence").json() == []
    client.delete(path)


def test_located_manual_proposals_are_dated_and_separate_from_comparable_drafts():
    project = _proposal_case()
    proposal = project.pop("product_mix")[0]
    located = {**proposal,
               "sourceDocument": {"archiveId": "verified-price-document"},
               "sourceLocator": {"pageNumber": 2}}
    project["market"] = {"priceBenchmarkProposals": {
        "market-proposal:developer": located,
        "market-proposal:sales-agent": {**located, "dataProvider": "sales_agent", "pricePerPy": 55_000_000},
        "market-proposal:unsupported": {**proposal, "pricePerPy": 43_000_000},
    }}
    result = analyze_price_benchmark(project, as_of=date(2026, 12, 3))
    assert [row["provider"] for row in result["subjects"]] == ["developer", "sales_agent"]
    assert [row["sourceLocator"]["pageNumber"] for row in result["subjects"]] == [2, 2]
    assert all(row["status"] == "insufficient_data" for row in result["subjects"])

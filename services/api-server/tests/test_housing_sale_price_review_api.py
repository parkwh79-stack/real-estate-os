"""A document price can be compared without adopting an input or approving a finding."""

from copy import deepcopy
from datetime import date

import pytest

from routers import projects
from test_normalized_project_events import normalized_events  # noqa: F401
from use_cases import legal_intelligence


ARCHIVE_ID = "a" * 64
PREVIEW_URL = "/projects/p/housing-sale-price-review/preview"


@pytest.fixture
def housing_price_api(normalized_events, monkeypatch):
    authority, events, client = normalized_events
    authority.row["source_documents"] = [{"archiveId": ARCHIVE_ID, "originalFileName": "분양가격 승인.pdf"}]
    monkeypatch.setattr(
        projects.UploadArchiveRepository,
        "resolve_view_metadata",
        lambda _repository, project_id, document: {"archiveId": document["archiveId"]}
        if project_id == "p" else None,
    )
    proposal = {
        "housingType": "84A",
        "unitCount": 25,
        "proposedPricePerUnitKrw": 625_000_000,
    }
    return authority, events, client, proposal


def test_missing_document_keeps_difference_unknown_and_does_not_research(housing_price_api, monkeypatch):
    authority, events, client, proposal = housing_price_api
    before = deepcopy(authority.row)

    def unexpected_lookup(_date):
        pytest.fail("Law lookup must be explicitly requested.")

    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", unexpected_lookup)
    response = client.post(PREVIEW_URL, json=proposal)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    result = response.json()
    assert result["status"] == "documents_required"
    assert result["applicabilityStatus"] == "unverified"
    assert result["amountVerification"] == "missing"
    assert result["proposedRevenueKrw"] == 15_625_000_000
    assert result["documentedUpperRevenueKrw"] is None
    assert result["differenceTotalKrw"] is None
    assert result["source"] is None
    assert result["lawResearch"] is None
    assert result["costEstimate"] is None
    assert len(result["requiredDocuments"]) == 2
    assert authority.row == before and events == []


@pytest.mark.parametrize(
    ("upper_price", "status", "per_unit_difference"),
    [
        (600_000_000, "exceeds_entered_limit", 25_000_000),
        (625_000_000, "within_entered_limit", 0),
        (650_000_000, "within_entered_limit", -25_000_000),
    ],
)
def test_compares_integer_krw_and_reports_archive_provenance(housing_price_api, upper_price, status, per_unit_difference):
    authority, events, client, proposal = housing_price_api
    before = deepcopy(authority.row)
    selection = {
        **proposal,
        "documentedUpperPricePerUnitKrw": upper_price,
        "source": {"documentSourceId": ARCHIVE_ID, "locator": "승인서 2쪽 / 84A 표"},
    }
    response = client.post(PREVIEW_URL, json=selection)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == status
    assert result["housingType"] == "84A"
    assert result["pricingUnit"] == "KRW_PER_HOUSING_UNIT"
    assert result["documentedUpperRevenueKrw"] == upper_price * 25
    assert result["differencePerUnitKrw"] == per_unit_difference
    assert result["differenceTotalKrw"] == per_unit_difference * 25
    assert result["applicabilityStatus"] == "unverified"
    assert result["amountVerification"] == "user_entered"
    assert result["source"] == {**selection["source"], "filename": "분양가격 승인.pdf"}
    assert authority.row == before and events == []


@pytest.mark.parametrize(
    ("details", "headers", "status"),
    [
        ({"source": {"documentSourceId": "b" * 64, "locator": "2쪽"}}, {}, 422),
        ({"source": {"documentSourceId": ARCHIVE_ID, "locator": " "}}, {}, 422),
        ({"source": None}, {}, 422),
        ({"documentedUpperPricePerUnitKrw": None}, {}, 422),
        ({"unitCount": 1.5}, {}, 422),
        ({"unitCount": True}, {}, 422),
        ({"unitCount": 100_000_000}, {}, 422),
        ({"proposedPricePerUnitKrw": 0}, {}, 422),
        ({"researchAsOfDate": "2025-02-29"}, {}, 422),
        ({}, {"x-test-deny": "1"}, 403),
        ({}, {"x-test-tenant": "tenant-b"}, 404),
    ],
)
def test_rejects_invalid_input_and_foreign_sources(housing_price_api, details, headers, status):
    authority, events, client, proposal = housing_price_api
    before = deepcopy(authority.row)
    response = client.post(PREVIEW_URL, json={
        **proposal,
        "documentedUpperPricePerUnitKrw": 600_000_000,
        "source": {"documentSourceId": ARCHIVE_ID, "locator": "2쪽"},
        **details,
    }, headers=headers)
    assert response.status_code == status, response.text
    assert authority.row == before and events == []


def test_lookup_date_is_optional_research_and_does_not_set_applicability(housing_price_api, monkeypatch):
    authority, events, client, proposal = housing_price_api
    before = deepcopy(authority.row)
    calls = []
    research = {
        "asOfDate": "2025-02-28",
        "lookupStatus": {"주택법": "verified"},
        "references": [{"title": "주택법"}],
        "requiredProjectEvidence": ["대상 확인 문서"],
    }

    def official_lookup(as_of_date):
        calls.append(as_of_date)
        return research

    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", official_lookup)
    response = client.post(PREVIEW_URL, json={**proposal, "researchAsOfDate": "2025-02-28"})
    assert response.status_code == 200, response.text
    assert response.json()["lawResearch"] == research
    assert response.json()["applicabilityStatus"] == "unverified"
    assert calls == [date(2025, 2, 28)]
    assert authority.row == before and events == []


BASIS_DATE = "2026-12-03"
COST_KEYS_AND_AMOUNTS = (
    ("landCost", 240_000_000),
    ("aboveGroundBasicConstructionCost", 300_000_000),
    ("belowGroundBasicConstructionCost", 60_000_000),
    ("constructionAddOns", 0),
)
OFFICIAL_LAW_VERSIONS = (
    ("주택법", "289171", "LSW/lsInfoP.do?lsiSeq="),
    ("주택법 시행령", "291993", "LSW/lsInfoP.do?lsiSeq="),
    ("공동주택 분양가격의 산정 등에 관한 규칙", "288503", "LSW/lsInfoP.do?lsiSeq="),
    ("분양가상한제 적용주택의 기본형건축비 및 가산비용", "2100000285100", "admRulLsInfoP.do?admRulSeq="),
)


def _cost_breakdown():
    return {
        "basisEvent": "recruitment_approval_application",
        "confirmedSameScope": True,
        **{
            key: {
                "amountPerUnitKrw": amount,
                "source": {"documentSourceId": ARCHIVE_ID, "locator": f"산정표 {index}쪽"},
            }
            for index, (key, amount) in enumerate(COST_KEYS_AND_AMOUNTS, start=1)
        },
    }


def _dated_law_research():
    return {
        "asOfDate": BASIS_DATE,
        "lookupStatus": {title: "published_edition" for title, _, _ in OFFICIAL_LAW_VERSIONS},
        "publicReferences": [
            {
                "title": title,
                "officialVersionId": version,
                "url": f"https://www.law.go.kr/{route}{version}",
                "requestedAsOfDate": BASIS_DATE,
            }
            for title, version, route in OFFICIAL_LAW_VERSIONS
        ],
    }


def test_cost_components_are_evidenced_and_calculation_changes_no_project_data(housing_price_api, monkeypatch):
    authority, events, client, proposal = housing_price_api
    before = deepcopy(authority.row)
    requested = []
    research = _dated_law_research()

    def lookup(as_of):
        requested.append(as_of)
        return research

    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", lookup)
    breakdown = _cost_breakdown()
    response = client.post(PREVIEW_URL, json={
        **proposal, "researchAsOfDate": BASIS_DATE, "costBreakdown": breakdown,
    })
    assert response.status_code == 200, response.text
    result = response.json()
    estimate = result["costEstimate"]
    assert estimate == {
        "status": "calculated",
        "provisionalReason": None,
        "ruleEditionId": "288503",
        "analysisOnly": True,
        "amountVerification": "user_entered",
        "basisEvent": "recruitment_approval_application",
        "basisDate": BASIS_DATE,
        "estimatedPricePerUnitKrw": 600_000_000,
        "estimatedRevenueKrw": 15_000_000_000,
        "differencePerUnitKrw": 25_000_000,
        "differenceTotalKrw": 625_000_000,
        "missingLawTitles": [],
        "formulaReference": {
            "title": OFFICIAL_LAW_VERSIONS[2][0],
            "article": "제7조",
            "officialVersionId": "288503",
            "url": "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=288503",
        },
        "components": [
            {
                "key": key,
                "amountPerUnitKrw": amount,
                "source": {**breakdown[key]["source"], "filename": "분양가격 승인.pdf"},
            }
            for key, amount in COST_KEYS_AND_AMOUNTS
        ],
    }
    assert result["applicabilityStatus"] == "unverified"
    assert result["documentedUpperPricePerUnitKrw"] is None
    assert result["lawResearch"] == research
    assert requested == [date(2026, 12, 3)]
    assert authority.row == before and events == []


@pytest.mark.parametrize("missing_reason", ["empty_link", "ambiguous_edition", "wrong_date", "candidate"])
def test_component_sum_remains_provisional_without_a_dated_law_source(housing_price_api, monkeypatch, missing_reason):
    _authority, _events, client, proposal = housing_price_api
    research = _dated_law_research()
    notice = research["publicReferences"][-1]
    if missing_reason == "empty_link":
        notice["url"] = ""
    elif missing_reason == "ambiguous_edition":
        research["publicReferences"].append({**notice, "officialVersionId": "2100000255562"})
    elif missing_reason == "wrong_date":
        notice["requestedAsOfDate"] = "2026-12-02"
    else:
        research["lookupStatus"][notice["title"]] = "unverified"
        research["candidateReferences"] = [notice]
    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", lambda _as_of: research)

    result = client.post(PREVIEW_URL, json={
        **proposal, "researchAsOfDate": BASIS_DATE, "costBreakdown": _cost_breakdown(),
    })
    assert result.status_code == 200, result.text
    estimate = result.json()["costEstimate"]
    assert estimate["status"] == "provisional"
    assert estimate["missingLawTitles"] == [notice["title"]]
    assert estimate["provisionalReason"] == "law_editions_unverified"
    assert estimate["estimatedPricePerUnitKrw"] == 600_000_000


def test_an_official_but_unreviewed_formula_edition_keeps_a_provisional_sum(housing_price_api, monkeypatch):
    _authority, _events, client, proposal = housing_price_api
    research = _dated_law_research()
    rule = research["publicReferences"][2]
    rule.update(officialVersionId="243945", url="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=243945")
    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", lambda _as_of: research)
    response = client.post(PREVIEW_URL, json={
        **proposal, "researchAsOfDate": BASIS_DATE, "costBreakdown": _cost_breakdown(),
    })
    assert response.status_code == 200, response.text
    estimate = response.json()["costEstimate"]
    assert estimate["status"] == "provisional"
    assert estimate["provisionalReason"] == "formula_edition_unsupported"
    assert estimate["ruleEditionId"] == "243945"
    assert estimate["missingLawTitles"] == []
    assert estimate["formulaReference"] is None
    assert estimate["estimatedPricePerUnitKrw"] == 600_000_000
    assert estimate["differenceTotalKrw"] == 625_000_000


def test_cost_estimate_without_proposal_does_not_invent_a_gap(housing_price_api, monkeypatch):
    _authority, _events, client, proposal = housing_price_api
    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", lambda _as_of: _dated_law_research())
    proposal.pop("proposedPricePerUnitKrw")

    legacy = client.post(PREVIEW_URL, json=proposal)
    assert legacy.status_code == 422
    response = client.post(PREVIEW_URL, json={
        **proposal, "researchAsOfDate": BASIS_DATE, "costBreakdown": _cost_breakdown(),
    })
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["proposedRevenueKrw"] is None
    assert result["costEstimate"]["estimatedRevenueKrw"] == 15_000_000_000
    assert result["costEstimate"]["differencePerUnitKrw"] is None
    assert result["costEstimate"]["differenceTotalKrw"] is None


@pytest.mark.parametrize(
    ("component_key", "changes"),
    [
        ("landCost", {"amountPerUnitKrw": 0}),
        ("aboveGroundBasicConstructionCost", {"amountPerUnitKrw": 0}),
        ("landCost", {"amountPerUnitKrw": 2**53 - 1}),
        ("constructionAddOns", {"amountPerUnitKrw": True}),
        ("constructionAddOns", {"amountPerUnitKrw": -1}),
        ("constructionAddOns", {"source": {"documentSourceId": "b" * 64, "locator": "1쪽"}}),
        ("constructionAddOns", {"source": {"documentSourceId": ARCHIVE_ID, "locator": " "}}),
    ],
)
def test_invalid_components_fail_before_law_lookup(housing_price_api, monkeypatch, component_key, changes):
    authority, events, client, proposal = housing_price_api
    before = deepcopy(authority.row)

    def unexpected_lookup(_as_of):
        pytest.fail("An invalid or unbound amount must fail before the law lookup.")

    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", unexpected_lookup)
    breakdown = _cost_breakdown()
    breakdown[component_key].update(changes)
    response = client.post(PREVIEW_URL, json={
        **proposal, "researchAsOfDate": BASIS_DATE, "costBreakdown": breakdown,
    })
    assert response.status_code == 422, response.text
    assert authority.row == before and events == []


def test_breakdown_configuration_requires_complete_components_confirmation_and_date(housing_price_api, monkeypatch):
    _authority, _events, client, proposal = housing_price_api

    def unexpected_lookup(_as_of):
        pytest.fail("Someday dates and incomplete scope cannot resolve law editions.")

    monkeypatch.setattr(legal_intelligence, "lookup_housing_sale_price_law_research", unexpected_lookup)
    complete = _cost_breakdown()
    absent = {key: value for key, value in complete.items() if key != "belowGroundBasicConstructionCost"}
    for date_value, breakdown in (
        (None, complete),
        (BASIS_DATE, absent),
        (BASIS_DATE, {**complete, "confirmedSameScope": False}),
        (BASIS_DATE, {**complete, "confirmedSameScope": 1}),
        (BASIS_DATE, {**complete, "basisEvent": "construction_start"}),
    ):
        response = client.post(PREVIEW_URL, json={
            **proposal, "researchAsOfDate": date_value, "costBreakdown": breakdown,
        })
        assert response.status_code == 422, response.text

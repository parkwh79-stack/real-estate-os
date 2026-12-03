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

"""Tenant-scoped collateral review keeps analysis and lending authority separate."""
from copy import deepcopy

import pytest

from routers import projects
from test_feasibility_review_authorization import analysis_authority  # noqa: F401
from test_normalized_project_events import normalized_events  # noqa: F401


LENDER = "a" * 64
APPRAISAL = "b" * 64
PNU = "1111010100100010000"
OTHER_PNU = "1111010100100020000"
URL = "/projects/p/collateral-review"


@pytest.fixture
def collateral_project(analysis_authority, monkeypatch):
    authority, events, client = analysis_authority
    authority.row.update({
        "source_documents": [
            {"archiveId": LENDER, "originalFileName": "대주 담보목록.pdf"},
            {"archiveId": APPRAISAL, "originalFileName": "감정평가서.pdf"},
        ],
        "landLedger": {"parcels": [{"pnu": PNU}, {"pnu": OTHER_PNU, "excludedFromProject": True}]},
        "feasibility_input": {"appraisal_value": 20_000},
        "creditDecision": {"status": "hold"},
    })
    available = {LENDER, APPRAISAL}

    def resolve(_self, project_id, document):
        assert project_id == "p"
        archive_id = document["archiveId"]
        return {"archiveId": archive_id} if archive_id in available else None

    monkeypatch.setattr(projects.UploadArchiveRepository, "resolve_view_metadata", resolve)
    return authority, events, client, available


def _selection():
    return {
        "lender": {"archiveId": LENDER, "location": "3쪽 담보목록", "pnus": [PNU]},
        "appraisal": {"archiveId": APPRAISAL, "location": "7쪽 평가 대상", "pnus": [PNU],
                      "valuationDate": "2026-11-25", "amountKrw": 100_000},
    }


def _preview(client, selection):
    response = client.post(URL + "/preview", json=selection)
    assert response.status_code == 200, response.text
    return response.json()


def _save_payload(selection, preview):
    return {**selection, "expectedReviewHash": preview["reviewHash"], "previousReviewHash": preview["previousReviewHash"]}


def test_collateral_review_checks_authority_saves_reopens_and_rechecks_sources(collateral_project):
    authority, events, client, available = collateral_project
    original = deepcopy(authority.row)
    selection = _selection()

    assert client.get(URL, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    assert client.post(URL + "/preview", json=selection, headers={"x-test-role": "viewer"}).status_code == 403
    foreign = _selection()
    foreign["appraisal"]["archiveId"] = "c" * 64
    assert client.post(URL + "/preview", json=foreign).status_code == 422
    assert client.put("/projects/p", json={"collateralReview": {"status": "matched"}}).status_code == 400
    assert client.get(URL).json()["saved"] is None
    assert authority.row == original

    preview = _preview(client, selection)
    assert preview["status"] == "matched" and preview["previousReviewHash"] is None
    assert preview["appraisal"]["fileName"] == "감정평가서.pdf"
    assert preview["rows"] == [{"pnu": PNU, "ledgerStatus": "included", "inLender": True, "inAppraisal": True}]
    assert authority.row == original and events == []

    payload = _save_payload(selection, preview)
    assert client.put(URL, json=payload, headers={"x-test-role": "viewer"}).status_code == 403
    changed = deepcopy(payload)
    changed["appraisal"]["amountKrw"] += 1
    assert client.put(URL, json=changed).status_code == 409
    saved = client.put(URL, json=payload)
    assert saved.status_code == 200, saved.text
    review = saved.json()
    assert review["analysisOnly"] and not review["reportEligible"]
    assert review["reviewedBy"] == "verified-analysis-user"
    assert authority.row["feasibility_input"] == original["feasibility_input"]
    assert authority.row["creditDecision"] == original["creditDecision"]
    assert client.get(URL).json()["saved"] == review
    assert client.get(URL).json()["isCurrent"] is True

    assert client.put(URL, json=payload).json() == review
    review_events = [params for _, params in events if params[1] == "collateral_review_saved"]
    assert len(review_events) == 2
    assert all(params[0] == review["reviewEventId"] for params in review_events)
    available.remove(APPRAISAL)
    state = client.get(URL).json()
    assert state["isCurrent"] is False and state["saved"] == review
    available.add(APPRAISAL)

    authority.row["landLedger"]["parcels"][0]["excludedFromProject"] = True
    assert client.get(URL).json()["isCurrent"] is False
    assert client.put(URL, json=payload).status_code == 409
    assert authority.row["collateralReview"] == review


def test_appraisal_scope_preview_checks_archive_and_ledger_without_saving(collateral_project):
    authority, events, client, available = collateral_project
    unlisted = "1111010100100030000"
    original = deepcopy(authority.row)
    selection = {
        "mode": "appraisal_only",
        "appraisal": {"archiveId": APPRAISAL, "location": "9~10쪽 감정평가명세표", "pnus": [unlisted, OTHER_PNU, PNU]},
    }
    assert client.post(URL + "/preview", json=selection, headers={"x-test-role": "viewer"}).status_code == 403
    assert client.post(URL + "/preview", json=selection, headers={"x-test-tenant": "tenant-b"}).status_code == 404
    response = client.post(URL + "/preview", json=selection)
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    result = response.json()
    assert result["status"] == "appraisal_only"
    assert result["appraisal"]["fileName"] == "감정평가서.pdf"
    assert result["analysisOnly"] is True and result["reportEligible"] is False
    assert result["rows"] == [
        {"pnu": PNU, "ledgerStatus": "included", "inAppraisal": True},
        {"pnu": OTHER_PNU, "ledgerStatus": "excluded", "inAppraisal": True},
        {"pnu": unlisted, "ledgerStatus": "unlisted", "inAppraisal": True},
    ]
    assert {"reviewHash", "previousReviewHash", "lender"}.isdisjoint(result)
    assert client.put(URL, json=selection).status_code == 422
    assert client.get(URL).json()["saved"] is None

    available.remove(APPRAISAL)
    assert client.post(URL + "/preview", json=selection).status_code == 422
    assert authority.row == original and events == []


def test_same_preview_cannot_replace_a_concurrent_different_review(collateral_project):
    authority, _events, client, _available = collateral_project
    original = _selection()
    first = _save_payload(original, _preview(client, original))
    changed = deepcopy(original)
    changed["appraisal"]["pnus"] = [OTHER_PNU]
    changed["appraisal"].pop("amountKrw")
    second = _save_payload(changed, _preview(client, changed))

    initial = client.put(URL, json=first)
    assert initial.status_code == 200, initial.text
    assert client.put(URL, json=second).status_code == 409
    assert authority.row["collateralReview"]["reviewHash"] == first["expectedReviewHash"]

    preview = _preview(client, changed)
    assert preview["status"] == "needs_review"
    assert [row["ledgerStatus"] for row in preview["rows"]] == ["included", "excluded"]
    saved = client.put(URL, json=_save_payload(changed, preview))
    assert saved.status_code == 200, saved.text
    assert saved.json()["appraisal"]["amountKrw"] is None
    assert client.get(URL).json()["isCurrent"] is True

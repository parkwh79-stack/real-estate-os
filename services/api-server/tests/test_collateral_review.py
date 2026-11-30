from copy import deepcopy

import pytest
from pydantic import ValidationError

from use_cases.collateral_review import (
    CollateralReviewSave,
    CollateralReviewSelection,
    build_collateral_review,
    is_collateral_review_current,
)


FIRST = "1111010100100010000"
SECOND = "1111010100100020000"
THIRD = "1111010100200030000"
LENDER = "a" * 64
APPRAISAL = "b" * 64
SOURCES = {
    LENDER: {"archiveId": LENDER, "fileName": "대주 담보목록.xlsx"},
    APPRAISAL: {"archiveId": APPRAISAL, "fileName": "감정평가서.pdf"},
}


def selection_data():
    return {
        "lender": {"archiveId": LENDER, "location": "담보!A10:B11", "pnus": [SECOND, FIRST]},
        "appraisal": {"archiveId": APPRAISAL, "location": "16쪽", "pnus": [FIRST, SECOND],
                      "valuationDate": "2026-11-01", "amountKrw": 4_000_000_000},
    }


def test_review_matches_exact_scope_and_keeps_analysis_only_source_evidence():
    project = {
        "id": "p",
        "landLedger": {"parcels": [{"pnu": FIRST, "lotNumber": "1"}, {"PNU": SECOND}]},
        "source_documents": [{"archiveId": LENDER, "originalFileName": SOURCES[LENDER]["fileName"]},
                             {"originalFileHash": APPRAISAL, "originalFileName": SOURCES[APPRAISAL]["fileName"]}],
    }
    selection = CollateralReviewSelection.model_validate(selection_data())
    review = build_collateral_review(project, selection, SOURCES)

    assert review["status"] == "matched"
    assert review["analysisOnly"] and review["reportEligible"] is False
    assert review["lender"]["pnus"] == [FIRST, SECOND]
    assert review["lender"]["fileName"] == "대주 담보목록.xlsx"
    assert review["appraisal"]["valuationDate"] == "2026-11-01"
    assert review["appraisal"]["amountKrw"] == 4_000_000_000
    assert all(row["inLender"] and row["inAppraisal"] and row["ledgerStatus"] == "included"
               for row in review["rows"])

    saved = {**review, "reviewedAt": "2026-11-30T07:00:00+00:00"}
    assert is_collateral_review_current(project, saved)
    assert not is_collateral_review_current({**project, "id": "another-project"}, saved)
    assert not is_collateral_review_current(project, {**saved, "reportEligible": True})
    assert not is_collateral_review_current({**project, "source_documents": project["source_documents"][:1]}, saved)
    renamed = deepcopy(project)
    renamed["source_documents"][1]["originalFileName"] = "교체된 감정평가서.pdf"
    assert not is_collateral_review_current(renamed, saved)

    project["landLedger"]["parcels"].reverse()
    project["landLedger"]["parcels"].append({"pnu": THIRD})
    assert build_collateral_review(project, selection, SOURCES) == review
    assert is_collateral_review_current(project, saved)
    project["landLedger"]["parcels"][0]["excludedFromProject"] = True
    assert not is_collateral_review_current(project, saved)


def test_review_explains_list_disagreement_and_distinguishes_unlisted_excluded_and_duplicate():
    project = {"land_acquisition": [
        {"pnu": FIRST}, {"resolvedPnu": FIRST}, {"pnu": SECOND, "includedInProject": False},
        {"pnu": THIRD, "pnuResolution": {"reason": "conflicting_existing_pnu"}},
    ]}
    data = selection_data()
    data["appraisal"]["pnus"] = [FIRST, THIRD]
    review = build_collateral_review(project, CollateralReviewSelection.model_validate(data), SOURCES)

    assert review["status"] == "needs_review"
    assert review["rows"] == [
        {"pnu": FIRST, "ledgerStatus": "duplicate", "inLender": True, "inAppraisal": True},
        {"pnu": SECOND, "ledgerStatus": "excluded", "inLender": True, "inAppraisal": False},
        {"pnu": THIRD, "ledgerStatus": "unlisted", "inLender": False, "inAppraisal": True},
    ]


@pytest.mark.parametrize(("ledger_rows", "status"), [
    ([], "unlisted"),
    ([{"pnu": SECOND, "excludedFromProject": True}], "excluded"),
    ([{"pnu": SECOND}, {"pnu": SECOND}], "duplicate"),
    ([{"pnu": SECOND, "lotNumber": "3"}], "unlisted"),
    ([{"pnu": SECOND, "pnuMatchMethod": "legal_dong_code_and_normalized_lot"}], "unlisted"),
])
def test_agreeing_lists_still_require_a_unique_included_ledger_identity(ledger_rows, status):
    project = {"landLedger": {"parcels": [{"pnu": FIRST}, *ledger_rows]}}
    selection = CollateralReviewSelection.model_validate(selection_data())
    review = build_collateral_review(project, selection, SOURCES)
    assert review["status"] == "needs_review"
    assert review["rows"][1]["ledgerStatus"] == status
    assert review["rows"][1]["inLender"] and review["rows"][1]["inAppraisal"]


def test_a_subset_can_match_and_missing_appraised_amount_stays_empty():
    project = {"landLedger": {"parcels": [{"pnu": pnu} for pnu in (FIRST, SECOND, THIRD)]}}
    data = selection_data()
    data["appraisal"].pop("amountKrw")
    review = build_collateral_review(project, CollateralReviewSelection.model_validate(data), SOURCES)
    assert review["status"] == "matched"
    assert review["appraisal"]["amountKrw"] is None
    assert len(review["rows"]) == 2


@pytest.mark.parametrize(("field", "value"), [
    ("pnus", [FIRST, FIRST]),
    ("pnus", ["1111010100300030000"]),
    ("pnus", [1111010100100010000]),
    ("pnus", []),
    ("valuationDate", "2026-02-29"),
    ("valuationDate", "20261101"),
    ("amountKrw", True),
    ("amountKrw", 1.5),
    ("amountKrw", 0),
    ("amountKrw", 1_000_000_000_000_001),
    ("location", " "),
    ("archiveId", "not-an-archive"),
])
def test_appraisal_input_rejects_invalid_scope_or_values(field, value):
    data = selection_data()
    data["appraisal"][field] = value
    with pytest.raises(ValidationError):
        CollateralReviewSelection.model_validate(data)


def test_same_archive_is_allowed_for_distinct_locations_but_one_location_is_not_two_sources():
    data = selection_data()
    data["appraisal"]["archiveId"] = LENDER
    CollateralReviewSelection.model_validate(data)
    data["appraisal"]["location"] = "  담보!A10:B11  "
    with pytest.raises(ValidationError):
        CollateralReviewSelection.model_validate(data)


def test_save_requires_previous_review_hash_field_and_does_not_change_content_hash():
    data = selection_data()
    before = build_collateral_review({}, CollateralReviewSelection.model_validate(data), SOURCES)
    payload = {**data, "expectedReviewHash": before["reviewHash"]}
    with pytest.raises(ValidationError):
        CollateralReviewSave.model_validate(payload)
    saved_selection = CollateralReviewSave.model_validate({**payload, "previousReviewHash": None})
    after = build_collateral_review({}, saved_selection, SOURCES)
    assert after == before


def test_source_binding_must_match_selected_archive():
    sources = deepcopy(SOURCES)
    sources[APPRAISAL]["archiveId"] = LENDER
    with pytest.raises(ValueError, match="보관 원본"):
        build_collateral_review({}, CollateralReviewSelection.model_validate(selection_data()), sources)

from copy import deepcopy

import pytest
from pydantic import ValidationError

from use_cases.draw_condition_review import (
    DrawConditionReview,
    draw_condition_archive_ids,
    prepare_draw_condition_review,
)


AGREEMENT = "a" * 64
PERMIT = "b" * 64
CONFIRMATION = "c" * 64
DRAW_DATE = "2026-11-15"


def _source(archive_id, location):
    return {"archiveId": archive_id, "location": location}


def _evidence(day, archive_id, location):
    return {"date": day, "source": _source(archive_id, location)}


def _condition():
    return {
        "label": "착공 신고 수리",
        "agreement": _source(AGREEMENT, "제7조 제2항"),
        "permitCondition": _source(PERMIT, "3쪽 제4항"),
        "fulfillment": _evidence("2026-11-14", PERMIT, "3쪽 제4항"),
        "lenderConfirmation": _evidence(DRAW_DATE, CONFIRMATION, "2쪽"),
    }


def _binding(*conditions):
    return {"trancheId": "선순위", "drawDate": DRAW_DATE, "conditions": list(conditions or (_condition(),))}


def _reviews(*bindings):
    return DrawConditionReview.model_validate({"bindings": list(bindings or (_binding(),))})


def _assumptions(other_conditions=True):
    return {
        "tranches": [
            {"trancheId": "선순위", "draws": [
                {"date": DRAW_DATE, "amount": 10_000, "conditionsMet": other_conditions},
                {"date": "2026-11-17", "amount": 20_000, "conditionsMet": True},
            ]},
            {"trancheId": "중순위", "draws": [{"date": DRAW_DATE, "amount": 30_000, "conditionsMet": False}]},
        ],
    }


def _sources():
    return {archive_id: {"archiveId": archive_id, "fileName": name} for archive_id, name in (
        (AGREEMENT, "대출약정.pdf"), (PERMIT, "인허가 공문.pdf"), (CONFIRMATION, "대주 확인.pdf"),
    )}


@pytest.mark.parametrize(("fulfilled", "confirmed", "status"), [
    (None, None, "fulfillment_missing"),
    ("2026-11-17", None, "fulfilled_after_draw"),
    ("2026-11-14", None, "lender_confirmation_missing"),
    ("2026-11-14", "2026-11-16", "confirmed_after_draw"),
    ("2026-11-14", DRAW_DATE, "met"),
    (DRAW_DATE, DRAW_DATE, "met"),
])
def test_evidence_status_is_scoped_to_target_draw(fulfilled, confirmed, status):
    condition = _condition()
    condition["fulfillment"] = _evidence(fulfilled, PERMIT, "3쪽") if fulfilled else None
    condition["lenderConfirmation"] = _evidence(confirmed, CONFIRMATION, "2쪽") if confirmed else None
    assumptions = _assumptions()
    original = deepcopy(assumptions)

    effective, review = prepare_draw_condition_review(assumptions, _reviews(_binding(condition)), _sources())

    assert assumptions == original
    assert effective["tranches"][0]["draws"][0]["conditionsMet"] is (status == "met")
    assert effective["tranches"][0]["draws"][1] == assumptions["tranches"][0]["draws"][1]
    assert effective["tranches"][1] == assumptions["tranches"][1]
    binding = review["bindings"][0]
    assert binding["status"] == ("met" if status == "met" else "blocked")
    assert binding["otherConditionsMet"] is True
    record = binding["conditions"][0]
    assert record["status"] == status
    assert record["agreement"] == {**condition["agreement"], "fileName": "대출약정.pdf"}
    assert record["permitCondition"] == {**condition["permitCondition"], "fileName": "인허가 공문.pdf"}
    assert record["fulfillment"] == (
        {"date": fulfilled, "source": {**condition["fulfillment"]["source"], "fileName": "인허가 공문.pdf"}}
        if fulfilled else None
    )
    assert record["lenderConfirmation"] == (
        {"date": confirmed, "source": {**condition["lenderConfirmation"]["source"], "fileName": "대주 확인.pdf"}}
        if confirmed else None
    )
    assert review["analysisOnly"] is True and review["reportEligible"] is False


def test_all_linked_conditions_and_existing_flag_must_be_met():
    supported = _condition()
    missing = {**supported, "agreement": _source(AGREEMENT, "제8조"), "lenderConfirmation": None}
    for other_conditions, conditions, statuses in (
        (True, [supported, missing], ["met", "lender_confirmation_missing"]),
        (False, [supported], ["met"]),
    ):
        effective, review = prepare_draw_condition_review(
            _assumptions(other_conditions), _reviews(_binding(*conditions)), _sources(),
        )
        binding = review["bindings"][0]
        assert binding["status"] == "blocked"
        assert binding["otherConditionsMet"] is other_conditions
        assert [condition["status"] for condition in binding["conditions"]] == statuses
        assert effective["tranches"][0]["draws"][0]["conditionsMet"] is False


@pytest.mark.parametrize("overrides", [{"trancheId": "다른 대출"}, {"drawDate": "2026-11-30"}])
def test_nonexistent_target_is_rejected(overrides):
    with pytest.raises(ValueError, match="대출 및 인출일"):
        prepare_draw_condition_review(_assumptions(), _reviews({**_binding(), **overrides}), _sources())


def test_duplicate_targets_in_model_are_rejected():
    assumptions = _assumptions()
    assumptions["tranches"][0]["draws"].append(deepcopy(assumptions["tranches"][0]["draws"][0]))
    with pytest.raises(ValueError, match="같은 날"):
        prepare_draw_condition_review(assumptions, _reviews(), _sources())
    assumptions = _assumptions()
    assumptions["tranches"].append(deepcopy(assumptions["tranches"][0]))
    with pytest.raises(ValueError, match="대출 식별자"):
        prepare_draw_condition_review(assumptions, _reviews(), _sources())


@pytest.mark.parametrize("flag", [None, 1, "true"])
def test_bound_readiness_is_strict_boolean(flag):
    with pytest.raises(ValueError, match="나머지 선행조건"):
        prepare_draw_condition_review(_assumptions(flag), _reviews(), _sources())


def test_only_scoped_archive_metadata_is_used():
    assert draw_condition_archive_ids(_reviews()) == {AGREEMENT, PERMIT, CONFIRMATION}
    sources = _sources()
    sources[CONFIRMATION]["archiveId"] = "d" * 64
    with pytest.raises(ValueError, match="보관 원본"):
        prepare_draw_condition_review(_assumptions(), _reviews(), sources)


def test_duplicate_request_keys_and_conditions_are_rejected():
    with pytest.raises(ValidationError, match="같은 인출일"):
        _reviews(_binding(), _binding())
    with pytest.raises(ValidationError, match="조건이 중복"):
        _reviews(_binding(_condition(), {**_condition(), "label": "다른 이름"}))


@pytest.mark.parametrize("field", ["agreement", "permitCondition", "fulfillment"])
def test_lender_confirmation_must_have_distinct_evidence(field):
    condition = _condition()
    source = condition[field] if field != "fulfillment" else condition[field]["source"]
    condition["lenderConfirmation"]["source"] = {**source, "location": " " + source["location"] + " "}
    with pytest.raises(ValidationError, match="원본 위치를 별도로"):
        _reviews(_binding(condition))


def test_bundled_document_different_locations_are_allowed():
    condition = _condition()
    condition["lenderConfirmation"]["source"] = _source(PERMIT, "대주 확인 7쪽")
    assert draw_condition_archive_ids(_reviews(_binding(condition))) == {AGREEMENT, PERMIT}


def test_permit_condition_cannot_be_the_same_location_as_agreement():
    condition = _condition()
    condition["permitCondition"] = condition["agreement"]
    with pytest.raises(ValidationError, match="약정 조항과 인허가"):
        _reviews(_binding(condition))


def test_invalid_date_and_reversed_chronology_are_rejected():
    with pytest.raises(ValidationError):
        _reviews({**_binding(), "drawDate": "2026-02-29"})
    condition = _condition()
    condition["lenderConfirmation"]["date"] = "2026-11-13"
    with pytest.raises(ValidationError, match="대주 확인일"):
        _reviews(_binding(condition))


def test_caller_cannot_set_evidence_status_or_file_name():
    condition = _condition()
    condition["status"] = "met"
    with pytest.raises(ValidationError):
        _reviews(_binding(condition))
    condition = _condition()
    condition["agreement"]["fileName"] = "대출약정.pdf"
    with pytest.raises(ValidationError):
        _reviews(_binding(condition))

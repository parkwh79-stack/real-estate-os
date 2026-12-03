from copy import deepcopy

import pytest
from pydantic import ValidationError

from core.dated_financing import run_dated_financing
from test_dated_financing import _loan, _scenario
from use_cases.draw_condition_review import DrawConditionReview
from use_cases.permit_schedule_review import PermitScheduleReview, permit_schedule_archive_ids, run_permit_schedule_review


PERMIT = "a" * 64
COST = "b" * 64
LOAN = "c" * 64
CONFIRMATION = "d" * 64


def _source(archive_id, location):
    return {"archiveId": archive_id, "location": location}


def _sources():
    return {
        archive_id: {"archiveId": archive_id, "fileName": name}
        for archive_id, name in (
            (PERMIT, "인허가 공문.pdf"), (COST, "공사비 지급 일정.xlsx"),
            (LOAN, "대출 약정.pdf"), (CONFIRMATION, "대주 확인서.pdf"),
        )
    }


def _movement(movement_id, day, kind, amount, shift=False, **kwargs):
    return {
        "movementId": movement_id, "label": movement_id, "date": day,
        "kind": kind, "amount": amount, "shiftWithPermit": shift, **kwargs,
    }


def _draw(tranche_id="senior", day="2024-02-28", shift=True):
    return {"trancheId": tranche_id, "drawDate": day, "shiftWithPermit": shift}


def _review(**overrides):
    return PermitScheduleReview.model_validate({
        "baselinePermitDate": "2024-02-28",
        "revisedPermitDate": "2024-03-02",
        "openingOperatingCash": 0,
        "operatingCashMovements": [],
        "operatingDraws": [_draw()],
        **overrides,
    })


def test_moved_payment_keeps_amount_and_hits_shortfall_when_draw_is_outside_window():
    assumptions = _scenario(
        _loan(drawAvailableThrough="2024-03-05"),
        openingRepaymentCash=36_620,
    )
    original = deepcopy(assumptions)
    selection = _review(
        revisedPermitDate="2024-03-09",
        permitSource=_source(PERMIT, "공문 1쪽"),
        operatingCashMovements=[
            _movement("착공 공사비", "2024-02-28", "construction_payment", 36_500, True,
                      source=_source(COST, "지급계획!B2")),
            _movement("영업수입", "2024-03-01", "receipt", 300),
            _movement("고정비", "2024-03-01", "other_payment", 300),
        ],
    )
    initial_selection = selection.model_dump()
    assert permit_schedule_archive_ids(selection) == {PERMIT, COST}

    baseline, revised, baseline_result, binding, comparison = run_permit_schedule_review(
        assumptions, selection, _sources(),
    )

    assert assumptions == original
    assert selection.model_dump() == initial_selection
    assert binding is None
    assert baseline == original and baseline_result == run_dated_financing(baseline)
    assert revised["tranches"][0]["maturityDate"] == "2024-03-11"
    assert revised["tranches"][0]["drawAvailableThrough"] == "2024-03-05"
    assert revised["tranches"][0]["rateSchedule"] == baseline["tranches"][0]["rateSchedule"]
    assert revised["openingRepaymentCash"] == 36_620
    assert comparison["delayDays"] == 10
    assert comparison["analysisOnly"] is True and comparison["reportEligible"] is False
    assert comparison["permitSource"] == {
        **_source(PERMIT, "공문 1쪽"), "fileName": "인허가 공문.pdf",
    }
    assert comparison["movedPayments"] == [{
        "movementId": "착공 공사비", "label": "착공 공사비", "amount": 36_500,
        "baselineDate": "2024-02-28", "revisedDate": "2024-03-09",
        "source": {**_source(COST, "지급계획!B2"), "fileName": "공사비 지급 일정.xlsx"},
    }]
    assert comparison["movedDraws"] == [{
        "trancheId": "senior", "requested": 36_500,
        "baselineDate": "2024-02-28", "revisedDate": "2024-03-09",
    }]
    baseline_case = comparison["baseline"]
    assert baseline_case["operatingLedger"][0] == {
        "date": "2024-02-28", "openingCash": 0, "receipts": 0, "operatingDrawn": 36_500,
        "constructionPayments": 36_500, "otherPayments": 0, "closingCash": 0, "shortfall": 0,
    }
    assert baseline_case["summary"]["firstOperatingShortfallDate"] is None
    assert baseline_case["summary"]["peakMaturityShortfall"] == 0
    revised_case = comparison["revised"]
    assert revised_case["draws"][0]["reason"] == "outside_draw_window"
    assert revised_case["summary"]["totalOperatingDrawn"] == 0
    assert revised_case["summary"]["firstOperatingShortfallDate"] == "2024-03-09"
    assert revised_case["summary"]["endingOperatingCash"] == -36_500
    assert revised_case["summary"]["peakOperatingShortfall"] == 36_500
    assert revised_case["operatingLedger"][0]["date"] == "2024-03-01"
    assert revised_case["operatingLedger"][0]["otherPayments"] == 300
    assert revised_case["summary"]["totalInterestAccrued"] == 0


def test_future_payment_and_draw_count_as_pending_and_fixed_cash_flows_stay_put():
    assumptions = _scenario(asOfDate="2024-03-01")
    selection = _review(
        openingOperatingCash=1_000,
        operatingCashMovements=[
            _movement("착공 공사비", "2024-02-28", "construction_payment", 35_000, True),
            _movement("고정비", "2024-03-01", "other_payment", 100),
        ],
    )
    _, _, _, _, result = run_permit_schedule_review(assumptions, selection, {})
    assert result["asOfDate"] == "2024-03-01"
    assert result["baseline"]["summary"]["pendingOperatingDrawCount"] == 0
    assert result["baseline"]["summary"]["pendingOperatingMovementCount"] == 0
    revised = result["revised"]
    assert revised["draws"] == []
    assert revised["summary"]["pendingOperatingDrawCount"] == 1
    assert revised["summary"]["pendingOperatingMovementCount"] == 1
    assert revised["summary"]["peakMaturityShortfall"] is None
    assert revised["summary"]["firstOperatingShortfallDate"] is None
    assert revised["summary"]["endingOperatingCash"] == 900
    assert [day["date"] for day in revised["operatingLedger"]] == ["2024-03-01"]


def test_same_date_operating_draws_aggregate_and_other_pf_draws_stay_outside_operating_cash():
    assumptions = _scenario(
        _loan(),
        _loan(trancheId="junior", repaymentPriority=2),
        _loan(trancheId="restricted", repaymentPriority=3),
    )
    selection = _review(
        operatingDraws=[_draw(shift=False), _draw("junior", shift=False)],
        operatingCashMovements=[
            _movement("공사비", "2024-02-28", "construction_payment", 76_000),
            _movement("운영수입", "2024-03-01", "receipt", 2_000),
        ],
    )
    _, _, _, _, result = run_permit_schedule_review(assumptions, selection, {})
    for case in (result["baseline"], result["revised"]):
        assert case["summary"]["totalDrawn"] == 109_500
        assert case["summary"]["totalOperatingDrawn"] == 73_000
        assert case["summary"]["firstOperatingShortfallDate"] == "2024-02-28"
        assert case["summary"]["peakOperatingShortfall"] == 3_000
        assert case["summary"]["endingOperatingCash"] == -1_000
        assert case["operatingLedger"][1]["openingCash"] == -3_000
        assert {row["trancheId"] for row in case["draws"]} == {"senior", "junior"}


@pytest.mark.parametrize("manual_flag", [True, False])
def test_shifted_draw_rechecks_original_manual_flag_and_keeps_actual_evidence_dates(manual_flag):
    assumptions = _scenario(_loan(draws=[{"date": "2024-02-28", "amount": 36_500, "conditionsMet": manual_flag}]))
    binding = DrawConditionReview.model_validate({"bindings": [{
        "trancheId": "senior",
        "drawDate": "2024-02-28",
        "conditions": [{
            "label": "착공 신고 수리",
            "agreement": _source(LOAN, "제8조"),
            "permitCondition": _source(PERMIT, "2쪽"),
            "fulfillment": {"date": "2024-02-28", "source": _source(PERMIT, "2쪽")},
            "lenderConfirmation": {"date": "2024-03-01", "source": _source(CONFIRMATION, "1쪽")},
        }],
    }]})
    initial_binding = binding.model_dump()
    baseline, revised, _, review, comparison = run_permit_schedule_review(
        assumptions, _review(), _sources(), binding,
    )
    assert baseline["tranches"][0]["draws"][0]["conditionsMet"] is False
    assert revised["tranches"][0]["draws"][0]["conditionsMet"] is manual_flag
    assert assumptions["tranches"][0]["draws"][0]["conditionsMet"] is manual_flag
    assert binding.model_dump() == initial_binding
    assert review["bindings"][0]["conditions"][0]["lenderConfirmation"]["date"] == "2024-03-01"
    before = comparison["baseline"]["draws"][0]
    after = comparison["revised"]["draws"][0]
    assert before["conditionReview"]["conditions"] == [
        {"label": "착공 신고 수리", "status": "confirmed_after_draw"},
    ]
    assert after["conditionReview"]["conditions"] == [{"label": "착공 신고 수리", "status": "met"}]
    assert after["conditionReview"]["otherConditionsMet"] is manual_flag
    assert after["reason"] == (None if manual_flag else "conditions_not_met")
    assert comparison["revised"]["summary"]["totalInterestAccrued"] == (90 if manual_flag else 0)
    assert run_dated_financing(revised)["draws"][0]["drawn"] == (36_500 if manual_flag else 0)


def test_shift_colliding_with_same_tranche_fixed_draw_is_rejected():
    assumptions = _scenario(_loan(draws=[
        {"date": "2024-02-28", "amount": 10_000, "conditionsMet": True},
        {"date": "2024-03-02", "amount": 10_000, "conditionsMet": True},
    ]))
    original = deepcopy(assumptions)
    with pytest.raises(ValueError, match="기존 인출일과 겹칩니다"):
        run_permit_schedule_review(assumptions, _review(), {})
    assert assumptions == original

    # Moving both rows at once frees the original second date.
    _, revised, _, _, _ = run_permit_schedule_review(
        assumptions, _review(operatingDraws=[_draw(), _draw(day="2024-03-02")]), {},
    )
    assert [row["date"] for row in revised["tranches"][0]["draws"]] == ["2024-03-02", "2024-03-05"]


def test_selections_must_reference_retained_financing_dates_and_scoped_sources():
    assumptions = _scenario()
    with pytest.raises(ValueError, match="금융 계획"):
        run_permit_schedule_review(assumptions, _review(operatingDraws=[_draw("unknown")]), {})
    with pytest.raises(ValueError, match="보관 원본"):
        run_permit_schedule_review(assumptions, _review(permitSource=_source(PERMIT, "1쪽")), {})
    with pytest.raises(ValueError, match="50년"):
        run_permit_schedule_review(
            assumptions, _review(operatingCashMovements=[_movement("지출", "2090-01-01", "other_payment", 1)]), {},
        )


@pytest.mark.parametrize("patch", [
    {"revisedPermitDate": "2024-02-28"},
    {"revisedPermitDate": "2024-02-30"},
    {"openingOperatingCash": -1},
    {"openingOperatingCash": True},
    {"operatingDraws": [_draw(), _draw(shift=False)]},
    {"operatingCashMovements": [_movement("영업수입", "2024-02-28", "receipt", 1, True)]},
    {"operatingCashMovements": [
        _movement("고정비", "2024-02-28", "other_payment", 1),
        _movement("고정비", "2024-03-01", "other_payment", 1),
    ]},
])
def test_malformed_or_ambiguous_permit_plan_rejected(patch):
    with pytest.raises(ValidationError):
        _review(**patch)

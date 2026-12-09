import pytest

from core.financial_input_validation import FinancialInputError
from core.pf_liquidity_sizing import size_incremental_pf


def test_sizes_exact_whole_won_for_largest_net_need_and_schedules_cash_movements():
    base = [
        ("2026-01", 100),
        ("2026-02", -100),
        ("2026-03", -200),
        ("2026-04", 4_000),
        ("2026-05", 200),
    ]

    result = size_incremental_pf(
        base,
        available_from_month="2026-01",
        maturity_month="2026-04",
        annual_interest_rate_pct=12,
        upfront_fee_rate_pct=2,
    )

    assert result["status"] == "covered_through_maturity"
    assert result["firstShortfallMonth"] == result["drawMonth"] == "2026-02"
    assert result["principalWon"] == 207  # 206 retains only 199 after March costs.
    assert result["upfrontFeeWon"] == 5
    assert result["totalCashInterestWon"] == 4
    assert result["minimumBaseCashWon"] == -200
    assert result["minimumProjectedCashWon"] == 0
    assert result["maturityShortfallWon"] == result["endingOutstandingPrincipalWon"] == 0
    assert [row["projectedClosingCashWon"] for row in result["monthly"]] == [100, 102, 0, 3991, 191]
    assert [row["principalRepaidWon"] for row in result["monthly"]] == [0, 0, 0, 207, 0]
    assert [row["baseClosingCashWon"] for row in result["monthly"]] == [amount for _, amount in base]


def test_uses_entered_cash_floor_and_marks_unmodeled_repayment():
    result = size_incremental_pf([("2026-12", 90), ("2027-01", 70)], minimum_cash_won=100)

    assert result["status"] == "covered_through_horizon"
    assert result["reason"] == "maturity_not_set"
    assert result["drawMonth"] == "2026-12"
    assert result["principalWon"] == result["endingOutstandingPrincipalWon"] == 30
    assert result["minimumProjectedCashWon"] == 100
    assert result["maturityShortfallWon"] is None


def test_baseline_covering_cash_floor_requires_no_incremental_financing():
    result = size_incremental_pf(
        [("2026-01", 30), ("2026-02", 20)],
        minimum_cash_won=20,
        annual_interest_rate_pct=12,
        maturity_month="2026-01",
        available_from_month="2026-04",
    )

    assert result["status"] == "not_needed"
    assert result["principalWon"] == 0
    assert result["drawMonth"] is result["firstShortfallMonth"] is result["firstUncoveredMonth"] is None


def test_does_not_post_a_draw_before_the_assumed_eligibility_month():
    result = size_incremental_pf(
        [("2026-01", 100), ("2026-02", -300), ("2026-03", 100)],
        available_from_month="2026-03",
    )

    assert result["status"] == "infeasible"
    assert result["reason"] == "shortfall_before_draw_availability"
    assert result["firstUncoveredMonth"] == "2026-02"
    assert result["principalWon"] is result["drawMonth"] is None
    assert result["minimumProjectedCashWon"] == -300


def test_maturity_shortfall_is_visible_and_increasing_loan_would_not_fix_it():
    result = size_incremental_pf(
        [("2026-01", -100), ("2026-02", 40)], minimum_cash_won=50, maturity_month="2026-02",
        upfront_fee_rate_pct=1,
    )

    assert result["status"] == "infeasible"
    assert result["reason"] == "repayment_headroom_insufficient"
    assert result["principalWon"] == 152
    assert result["firstUncoveredMonth"] == "2026-02"
    assert result["maturityShortfallWon"] == 12
    assert result["minimumProjectedCashWon"] == 38


def test_after_maturity_new_deficit_is_visible_even_after_modeled_payment():
    result = size_incremental_pf(
        [("2026-01", -100), ("2026-02", 10), ("2026-03", -1)],
        maturity_month="2026-02",
        annual_interest_rate_pct=12,
    )

    assert result["status"] == "infeasible"
    assert result["firstUncoveredMonth"] == "2026-03"
    assert result["maturityShortfallWon"] == 0
    assert result["minimumProjectedCashWon"] == -2


def test_reports_when_excess_financing_cost_cannot_be_covered_by_principal():
    balances = [("2026-01", -1), ("2026-02", -2)]
    assert size_incremental_pf(balances, upfront_fee_rate_pct=100)["reason"] == "financing_cost_exceeds_principal"

    result = size_incremental_pf(
        balances, upfront_fee_rate_pct=99, annual_interest_rate_pct=12,
    )

    assert result["status"] == "infeasible"
    assert result["reason"] == "financing_cost_exceeds_principal"
    assert result["principalWon"] is None


def test_maturity_beyond_available_rows_is_not_treated_as_repaid():
    result = size_incremental_pf([("2026-12", -5)], maturity_month="2027-01")

    assert result["status"] == "covered_through_horizon"
    assert result["reason"] == "maturity_outside_horizon"
    assert result["endingOutstandingPrincipalWon"] == 5
    assert result["maturityShortfallWon"] is None


@pytest.mark.parametrize(
    ("rows", "kwargs"),
    [
        ([], {}),
        ([("2026-11", 0), ("2027-01", 10)], {}),
        ([("2026-12", 0), ("2026-12", 10)], {}),
        ([("2026-13", 0)], {}),
        ([("2026-12", True)], {}),
        ([("2026-12", 1.1)], {}),
        ([("2026-12", 0)], {"minimum_cash_won": -1}),
        ([("2026-12", 0)], {"annual_interest_rate_pct": float("nan")}),
        ([("2026-12", 0)], {"annual_interest_rate_pct": True}),
        ([("2026-12", 0)], {"annual_interest_rate_pct": "1e-1111111"}),
        ([("2026-12", 0)], {"upfront_fee_rate_pct": 101}),
    ],
)
def test_rejects_invalid_month_alignment_currency_and_rates(rows, kwargs):
    with pytest.raises(FinancialInputError) as exc:
        size_incremental_pf(rows, **kwargs)
    assert exc.value.code == "invalid_pf_liquidity_sizing"

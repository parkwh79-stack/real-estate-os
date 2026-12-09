import pytest

from core.financial_input_validation import FinancialInputError
from core.pf_liquidity_sizing import compare_pf_draw_strategies, size_incremental_pf


def test_compares_two_draw_policies_against_the_same_reserve_and_fee_basis():
    balances = [("2026-01", -100), ("2026-02", 175), ("2026-03", -200), ("2026-04", 4000), ("2026-05", 200)]
    inputs = {"minimum_cash_won": 20, "annual_interest_rate_pct": 12, "upfront_fee_rate_pct": 2, "maturity_month": "2026-04"}
    comparison = compare_pf_draw_strategies(balances, **inputs)

    single = comparison["singleDraw"]
    staged = comparison["stagedDraw"]
    for field, value in size_incremental_pf(balances, **inputs).items():
        if field != "monthly":
            assert single[field] == value
    assert [row["projectedClosingCashWon"] for row in single["monthly"]] == [
        row["projectedClosingCashWon"] for row in size_incremental_pf(balances, **inputs)["monthly"]
    ]
    assert single["drawCount"] == 1
    assert staged["drawCount"] == 2
    assert staged["status"] == single["status"] == "covered_through_maturity"
    assert staged["totalFinancingCostWon"] < single["totalFinancingCostWon"]
    assert staged["endingOutstandingPrincipalWon"] == single["endingOutstandingPrincipalWon"] == 0
    assert staged["minimumProjectedCashWon"] == single["minimumProjectedCashWon"] == 20
    assert comparison["repaymentMode"] == "maturity_bullet"


def test_closing_interest_includes_current_draw_and_excludes_current_principal_repayment():
    result = compare_pf_draw_strategies(
        [("2026-01", -100), ("2026-02", 100), ("2026-03", 100), ("2026-04", 100)],
        annual_interest_rate_pct=12, upfront_fee_rate_pct=0, maturity_month="2026-03",
        interest_timing="closing", repayment_schedule_won={"2026-02": 50},
    )
    assert result["interestTiming"] == "closing"
    assert result["repaymentMode"] == "scheduled_fixed_won"
    assert result["repaymentSchedule"] == [{"month": "2026-02", "principalWon": 50}]
    for candidate in ("singleDraw", "stagedDraw"):
        plan = result[candidate]
        assert plan["principalWon"] == 102
        assert [item["interestWon"] for item in plan["monthly"]] == [2, 0, 0, 0]
        assert [item["principalRepaidWon"] for item in plan["monthly"]] == [0, 50, 52, 0]
        assert [item["closingPrincipalWon"] for item in plan["monthly"]] == [102, 52, 0, 0]


def test_inactive_restricted_cash_cannot_cover_operating_cost_and_is_only_used_for_principal():
    balances = [("2026-01", -30), ("2026-02", 100), ("2026-03", 100)]
    restricted = {"2026-01": 100, "2026-02": 100, "2026-03": 20}
    result = compare_pf_draw_strategies(balances, restricted_balances=restricted, maturity_month="2026-02")
    assert result["restrictedReserveBasis"] == "principal_only"
    for candidate in ("singleDraw", "stagedDraw"):
        plan = result[candidate]
        jan, feb, mar = plan["monthly"]
        assert plan["principalWon"] == 30
        assert jan["restrictedReservePaidWon"] == 0
        assert jan["projectedClosingCashWon"] == 0
        assert feb["restrictedReservePaidWon"] == 30
        assert feb["remainingRestrictedCashWon"] == 70
        assert feb["projectedClosingCashWon"] == 130
        assert mar["projectedClosingCashWon"] == 120
        assert mar["remainingRestrictedCashWon"] == 0
        assert plan["totalRestrictedReserveUsedWon"] == 30
        total_loan_cash = 0
        for month in plan["monthly"]:
            total_loan_cash += month["drawWon"] - month["principalRepaidWon"] - month["interestWon"] - month["feeWon"]
            assert month["projectedClosingCashWon"] + month["remainingRestrictedCashWon"] == month["projectedCombinedCashWon"]
            assert (month["baseClosingCashWon"] + month["baseRestrictedCashWon"] + total_loan_cash
                    == month["projectedCombinedCashWon"])


def test_includes_maturity_reserve_coverage_in_the_single_draw_bound():
    result = compare_pf_draw_strategies(
        [("2026-01", -5), ("2026-02", -60), ("2026-03", 0)], maturity_month="2026-02",
        restricted_balances={"2026-01": 100, "2026-02": 100, "2026-03": 0},
    )
    assert result["singleDraw"]["principalWon"] == 60
    assert result["singleDraw"]["firstUncoveredMonth"] is None
    assert result["stagedDraw"]["principalWon"] == 5
    assert result["stagedDraw"]["status"] == "infeasible"
    assert result["stagedDraw"]["maturityShortfallWon"] == 55


def test_reports_unpayable_scheduled_principal_under_the_as_needed_draw_path():
    result = compare_pf_draw_strategies(
        [("2026-01", -5), ("2026-02", 200), ("2026-03", 200)],
        maturity_month="2026-03", repayment_schedule_won={"2026-02": 100},
    )
    single, staged = result["singleDraw"], result["stagedDraw"]
    assert single["status"] == "covered_through_maturity"
    assert single["principalWon"] == 100
    assert single["monthly"][1]["principalRepaidWon"] == 100
    assert staged["status"] == "infeasible"
    assert staged["reason"] == "scheduled_principal_exceeds_drawn_balance"
    assert staged["monthly"][1]["scheduledPrincipalDueWon"] == 100
    assert staged["monthly"][1]["principalRepaidWon"] == 5
    assert staged["scheduledPrincipalShortfallWon"] == 95


def test_respects_draw_eligibility_and_reports_shortfall_after_maturity():
    comparison = compare_pf_draw_strategies(
        [("2026-01", -10), ("2026-02", -20), ("2026-03", 100), ("2026-04", -2)],
        available_from_month="2026-02", maturity_month="2026-03",
    )
    single, staged = comparison["singleDraw"], comparison["stagedDraw"]
    for plan in (single, staged):
        assert plan["status"] == "infeasible"
        assert plan["reason"] == "shortfall_before_draw_availability"
        assert plan["monthly"][0]["drawWon"] == plan["monthly"][2]["drawWon"] == plan["monthly"][3]["drawWon"] == 0
        assert plan["monthly"][3]["projectedClosingCashWon"] == -2
    assert staged["monthly"][1]["drawWon"] == 20


@pytest.mark.parametrize("kwargs", [
    {"repayment_schedule_won": {"2026-02": -1}},
    {"repayment_schedule_won": {"2026-02": 0}},
    {"repayment_schedule_won": {"2026-02": 1}, "maturity_month": "2026-02"},
    {"restricted_balances": {"2026-01": 0}},
    {"restricted_balances": {"2026-01": -1, "2026-02": 0}},
    {"interest_timing": "unknown"},
])
def test_validates_schedule_and_existing_reserve_inputs(kwargs):
    with pytest.raises(FinancialInputError) as exc:
        compare_pf_draw_strategies([("2026-01", -3), ("2026-02", 3)], **kwargs)
    assert exc.value.code == "invalid_pf_liquidity_sizing"

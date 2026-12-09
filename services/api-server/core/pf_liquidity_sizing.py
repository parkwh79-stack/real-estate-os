"""Size one incremental, indicative PF draw against a fixed monthly cash-flow run."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import ceil, floor
from typing import Sequence

from core.dated_financing import MAX_AMOUNT_KRW
from core.financial_input_validation import FinancialInputError


def _invalid(message: str) -> FinancialInputError:
    return FinancialInputError(message, code="invalid_pf_liquidity_sizing")


def _month_number(month: str) -> int:
    if isinstance(month, str) and len(month) == 7:
        try:
            day = date.fromisoformat(f"{month}-01")
            if day.isoformat()[:7] == month:
                return day.year * 12 + day.month
        except ValueError:
            pass
    raise _invalid("계산 기준월과 인출·만기월은 YYYY-MM 형식이어야 합니다.")


def _percent(value: Decimal | int | float | str) -> Fraction:
    if type(value) not in (Decimal, int, float, str) or len(str(value)) > 32:
        raise _invalid("연 금리와 선취수수료율은 0~100%로 입력해 주세요.")
    try:
        percent = Decimal(str(value))
    except InvalidOperation as exc:
        raise _invalid("연 금리와 선취수수료율은 0~100%로 입력해 주세요.") from exc
    if not percent.is_finite() or not 0 <= percent <= 100:
        raise _invalid("연 금리와 선취수수료율은 0~100%로 입력해 주세요.")
    if percent and percent.as_tuple().exponent < -12:
        raise _invalid("금리와 수수료율은 소수점 아래 12자리까지 입력할 수 있습니다.")
    return Fraction(percent) if percent else Fraction(0)


def _cash(value: int, *, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= MAX_AMOUNT_KRW:
        raise _invalid("현금잔액과 최소 보유액은 지원 범위의 원 단위 정수여야 합니다.")
    return value


def _validated_balances(monthly_balances: Sequence[tuple[str, int]]) -> tuple[int, list[tuple[str, int]]]:
    if not monthly_balances:
        raise _invalid("달력 기준월이 연결된 월별 현금흐름이 필요합니다.")

    first_month = _month_number(monthly_balances[0][0])
    balances = []
    for index, (month, cash) in enumerate(monthly_balances):
        if _month_number(month) != first_month + index:
            raise _invalid("중복되거나 건너뛴 기준월 없이 연속된 월별 현금흐름이 필요합니다.")
        balances.append((month, _cash(cash, minimum=-MAX_AMOUNT_KRW)))
    return first_month, balances


def _project(
    balances: Sequence[tuple[str, int]],
    draw_index: int,
    maturity_index: int,
    principal: int,
    monthly_rate: Fraction,
    fee_rate: Fraction,
) -> list[dict]:
    """Post modeled cash movements, keeping scheduled repayment visible even if unfunded."""
    loan_cash = 0
    prior_cost = 0
    result = []
    for index, (month, base_cash) in enumerate(balances):
        draw = fee = interest = repayment = 0
        if draw_index <= index <= maturity_index:
            cumulative_cost = ceil(principal * (fee_rate + (index - draw_index) * monthly_rate))
            if index == draw_index:
                draw, fee = principal, cumulative_cost
            else:
                interest = cumulative_cost - prior_cost
            prior_cost = cumulative_cost
            if index == maturity_index:
                repayment = principal
        loan_cash += draw - fee - interest - repayment
        result.append({
            "month": month,
            "baseClosingCashWon": base_cash,
            "drawWon": draw,
            "feeWon": fee,
            "interestWon": interest,
            "principalRepaidWon": repayment,
            "projectedClosingCashWon": base_cash + loan_cash,
        })
    return result


def size_incremental_pf(
    monthly_balances: Sequence[tuple[str, int]],
    *,
    minimum_cash_won: int = 0,
    available_from_month: str | None = None,
    maturity_month: str | None = None,
    annual_interest_rate_pct: Decimal | int | float | str = 0,
    upfront_fee_rate_pct: Decimal | int | float | str = 0,
) -> dict:
    """Use baseline month-end cash, including the baseline financing already booked.

    This is a single additional draw in the first shortfall month, posted before
    that month's closing balance. Unproved availability and any supplied rates
    are analysis assumptions. Interest begins the month after the draw. The
    fee plus accrued cash interest rounds up cumulatively to a whole won, and
    scheduled principal falls due after interest in the modeled maturity month.
    """
    floor = _cash(minimum_cash_won)
    annual_pct = _percent(annual_interest_rate_pct)
    upfront_pct = _percent(upfront_fee_rate_pct)
    monthly_rate = annual_pct / 1200
    fee_rate = upfront_pct / 100
    first_month, balances = _validated_balances(monthly_balances)

    horizon = len(balances)
    earliest = _month_number(available_from_month) - first_month if available_from_month is not None else None
    maturity = _month_number(maturity_month) - first_month if maturity_month is not None else horizon
    draw_index = next((index for index, (_, cash) in enumerate(balances) if cash < floor), None)
    first_shortfall_month = balances[draw_index][0] if draw_index is not None else None

    def outcome(principal: int | None, reason: str | None = None) -> dict:
        placed_draw = draw_index if principal and draw_index is not None else horizon
        monthly = _project(balances, placed_draw, maturity, principal or 0, monthly_rate, fee_rate)
        first_uncovered = next((row for row in monthly if row["projectedClosingCashWon"] < floor), None)
        has_maturity = 0 <= maturity < horizon
        if first_uncovered is not None:
            if reason is None:
                uncovered_index = _month_number(first_uncovered["month"]) - first_month
                reason = "repayment_headroom_insufficient" if uncovered_index >= maturity else "financing_cost_exceeds_cash_headroom"
            status = "infeasible"
        elif draw_index is None:
            status = "not_needed"
        elif has_maturity:
            status = "covered_through_maturity"
        else:
            status = "covered_through_horizon"
            reason = "maturity_not_set" if maturity_month is None else "maturity_outside_horizon"

        scheduled_repayment = sum(row["principalRepaidWon"] for row in monthly)
        return {
            "status": status,
            "reason": reason,
            "minimumCashWon": floor,
            "availableFromMonth": available_from_month,
            "maturityMonth": maturity_month,
            "annualInterestRatePct": float(annual_pct),
            "upfrontFeeRatePct": float(upfront_pct),
            "firstShortfallMonth": first_shortfall_month,
            "firstUncoveredMonth": first_uncovered["month"] if first_uncovered is not None else None,
            "drawMonth": first_shortfall_month if principal else None,
            "principalWon": principal,
            "minimumBaseCashWon": min(cash for _, cash in balances),
            "minimumProjectedCashWon": min(row["projectedClosingCashWon"] for row in monthly),
            "maturityShortfallWon": (
                max(0, floor - monthly[maturity]["projectedClosingCashWon"]) if scheduled_repayment else None
            ),
            "endingOutstandingPrincipalWon": (principal or 0) - scheduled_repayment,
            "totalCashInterestWon": sum(row["interestWon"] for row in monthly),
            "upfrontFeeWon": sum(row["feeWon"] for row in monthly),
            "monthly": monthly,
        }

    if draw_index is None:
        return outcome(0)
    if earliest is not None and earliest > draw_index:
        return outcome(None, "shortfall_before_draw_availability")
    if maturity <= draw_index:
        return outcome(None, "shortfall_not_before_maturity")

    required = 0
    for index in range(draw_index, min(maturity, horizon)):
        gap = floor - balances[index][1]
        if gap <= 0:
            continue
        retained_fraction = 1 - fee_rate - (index - draw_index) * monthly_rate
        if retained_fraction <= 0:
            return outcome(None, "financing_cost_exceeds_principal")
        # P - ceil(P * cost_rate) = floor(P * retained_fraction).
        required = max(required, ceil(gap / retained_fraction))

    if required > MAX_AMOUNT_KRW:
        return outcome(None, "principal_outside_supported_range")
    return outcome(required)


def _comparison_policy(
    monthly_balances: Sequence[tuple[str, int]],
    minimum_cash_won: int,
    available_from_month: str | None,
    maturity_month: str | None,
    annual_interest_rate_pct: Decimal | int | float | str,
    upfront_fee_rate_pct: Decimal | int | float | str,
    interest_timing: str,
    repayment_schedule_won: Mapping[str, int] | None,
    restricted_balances: Mapping[str, int] | None,
) -> _ComparisonPolicy:
    if interest_timing not in ("opening", "closing"):
        raise _invalid("이자 기준은 기초 또는 기말 원금으로 선택해 주세요.")
    floor = _cash(minimum_cash_won)
    first_month, balances = _validated_balances(monthly_balances)

    earliest = _month_number(available_from_month) - first_month if available_from_month is not None else 0
    maturity = _month_number(maturity_month) - first_month if maturity_month is not None else len(balances)
    if repayment_schedule_won is not None and not isinstance(repayment_schedule_won, Mapping):
        raise _invalid("회차별 상환액은 기준월과 원 단위 약정액으로 입력해 주세요.")
    schedule = {}
    for month, amount in (repayment_schedule_won or {}).items():
        index = _month_number(month) - first_month
        if not 0 <= index < min(maturity, len(balances)):
            raise _invalid("분할 상환월은 현금흐름 내에서 만기보다 앞선 달이어야 합니다.")
        amount = _cash(amount, minimum=1)
        schedule[index] = amount
    if restricted_balances is None:
        restricted = [0] * len(balances)
    else:
        if not isinstance(restricted_balances, Mapping) or set(restricted_balances) != {month for month, _ in balances}:
            raise _invalid("상환 제한자금도 모든 월의 원 단위 잔액이 필요합니다.")
        restricted = [_cash(restricted_balances[month]) for month, _ in balances]
    annual_pct = _percent(annual_interest_rate_pct)
    fee_pct = _percent(upfront_fee_rate_pct)
    return _ComparisonPolicy(balances, floor, earliest, maturity, annual_pct, fee_pct,
                             interest_timing, schedule, restricted, available_from_month, maturity_month)


@dataclass(frozen=True)
class _ComparisonPolicy:
    balances: list[tuple[str, int]]
    floor: int
    earliest: int
    maturity: int
    annual_pct: Fraction
    fee_pct: Fraction
    interest_timing: str
    schedule: dict[int, int]
    restricted_balances: list[int]
    available_from_month: str | None
    maturity_month: str | None

    @property
    def monthly_rate(self) -> Fraction:
        return self.annual_pct / 1200

    @property
    def draw_fee(self) -> Fraction:
        return self.fee_pct / 100

    @property
    def first_shortfall(self) -> int | None:
        return next((i for i, (_, cash) in enumerate(self.balances) if cash < self.floor), None)


def _restrict_bound(low: int, high: int, coefficient: Fraction, required: Fraction) -> tuple[int, int]:
    if coefficient > 0:
        return max(low, ceil(required / coefficient)), high
    if coefficient < 0:
        return low, min(high, floor(required / coefficient))
    return (low, high) if required <= 0 else (low, low - 1)


def _single_draw_bound(policy: _ComparisonPolicy) -> tuple[int | None, str | None]:
    draw = policy.first_shortfall
    if draw is None:
        return 0, None
    if policy.earliest > draw:
        return None, "shortfall_before_draw_availability"
    if policy.maturity <= draw:
        return None, "shortfall_not_before_maturity"
    if any(index <= draw for index in policy.schedule):
        return None, "scheduled_principal_before_first_draw"

    required = max(1, sum(policy.schedule.values()))
    upper = MAX_AMOUNT_KRW
    total_repayments = reserve_used = 0
    interest_saved = Fraction()
    closing_interest = policy.interest_timing == "closing"
    for index in range(draw, min(policy.maturity, len(policy.balances))):
        prior_repayments = total_repayments
        repayment = policy.schedule.get(index, 0)
        total_repayments += repayment
        restricted = policy.restricted_balances[index]
        reserve_used += min(repayment, max(0, restricted - reserve_used))
        interest_saved += policy.monthly_rate * (total_repayments if closing_interest else prior_repayments)
        retained = 1 - policy.draw_fee - (index - draw + int(closing_interest)) * policy.monthly_rate
        # The cash constraint is linear in the whole-won principal. Using
        # floor(P - accrued_cost) is exact because P itself is whole won.
        cash_needed = (policy.floor - policy.balances[index][1] + total_repayments
                       - min(reserve_used, restricted) - interest_saved)
        required, upper = _restrict_bound(required, upper, retained, cash_needed)
    if required > MAX_AMOUNT_KRW:
        return None, "principal_outside_supported_range"
    if required > upper:
        return None, "financing_cost_exceeds_principal"

    if policy.maturity < len(policy.balances):
        # At final repayment, reserve use is bounded by the remaining debt and
        # by the protected cash at maturity. Apply both linear constraints to
        # every future month because the underlying reserve can later decline.
        low, high = required, upper
        cost_rate = policy.draw_fee + (policy.maturity - draw) * policy.monthly_rate
        if not closing_interest:
            interest_saved += total_repayments * policy.monthly_rate
        latest_use = max(reserve_used, policy.restricted_balances[policy.maturity])
        for index in range(policy.maturity, len(policy.balances)):
            gap = policy.floor - policy.balances[index][1] - interest_saved
            low, high = _restrict_bound(low, high, 1 - cost_rate, gap + total_repayments - reserve_used)
            max_reserve_credit = min(latest_use, policy.restricted_balances[index])
            low, high = _restrict_bound(low, high, -cost_rate, gap - max_reserve_credit)
        if low <= high:
            return low, None
    # A pre-maturity candidate is still useful when the contemplated repayment
    # cannot be supported. The resulting uncovered month remains visible.
    return required, None


def _project_strategy(
    policy: _ComparisonPolicy,
    *,
    staged: bool,
    principal: int | None = None,
    initial_reason: str | None = None,
) -> dict:
    loan_cash = drawn = outstanding = reserve_used = 0
    cost_accrued = Fraction()
    monthly = []
    funding_error = initial_reason
    first_shortfall = policy.first_shortfall
    monthly_rate, fee_rate = policy.monthly_rate, policy.draw_fee
    closing_interest = policy.interest_timing == "closing"
    # For the staged policy, newly drawn money incurs fee and, with the closing
    # convention, interest in the same month.
    incremental_cost = fee_rate + (monthly_rate if closing_interest else 0)
    for index, (month, base) in enumerate(policy.balances):
        opening = outstanding
        due = 0
        if first_shortfall is not None and (staged or principal):
            due = opening if index == policy.maturity else policy.schedule.get(index, 0)
        repaid = min(due, opening)
        debt_after_repayment = opening - repaid
        repayment_gap = due - repaid
        restricted = policy.restricted_balances[index]
        reserve_paid = min(repaid, max(0, restricted - reserve_used))
        reserve_used += reserve_paid
        remaining_restricted = max(0, restricted - reserve_used)
        reserve_credit = restricted - remaining_restricted
        if repayment_gap:
            funding_error = funding_error or "scheduled_principal_exceeds_drawn_balance"

        base_interest = (debt_after_repayment if closing_interest else opening) * monthly_rate
        before_draw_cost_accrued = cost_accrued + base_interest
        cash_before_draw = (base + loan_cash + reserve_credit - repaid
                            - (ceil(before_draw_cost_accrued) - ceil(cost_accrued)))
        draw = 0
        gap = policy.floor - cash_before_draw
        if not staged and index == first_shortfall and principal:
            draw = principal
        elif staged and gap > 0 and policy.earliest <= index < policy.maturity:
            if incremental_cost >= 1:
                funding_error = funding_error or "financing_cost_exceeds_principal"
            else:
                # Solve for whole-won draw net of the rounded incremental cost.
                exact_gap = gap + before_draw_cost_accrued - ceil(before_draw_cost_accrued)
                gross = ceil(exact_gap / (1 - incremental_cost))
                if drawn + gross > MAX_AMOUNT_KRW:
                    funding_error = funding_error or "principal_outside_supported_range"
                else:
                    draw = gross

        exact_interest = base_interest + (draw * monthly_rate if closing_interest else 0)
        with_interest = cost_accrued + exact_interest
        interest_paid = ceil(with_interest) - ceil(cost_accrued)
        cost_accrued = with_interest + draw * fee_rate
        paid_fee = ceil(cost_accrued) - ceil(with_interest)
        loan_cash += draw - repaid - interest_paid - paid_fee
        drawn += draw
        outstanding = debt_after_repayment + draw
        monthly.append({
            "month": month, "baseClosingCashWon": base,
            "drawWon": draw, "feeWon": paid_fee, "interestWon": interest_paid,
            "principalRepaidWon": repaid, "projectedClosingCashWon": base + loan_cash + reserve_credit,
            "openingPrincipalWon": opening, "closingPrincipalWon": outstanding,
            "scheduledPrincipalDueWon": due, "principalRepaymentGapWon": repayment_gap,
            "baseRestrictedCashWon": restricted, "restrictedReservePaidWon": reserve_paid,
            "remainingRestrictedCashWon": remaining_restricted,
            "projectedCombinedCashWon": base + loan_cash + restricted,
        })
    return _comparison_result(policy, monthly, funding_error, staged=staged)


def _comparison_result(policy: _ComparisonPolicy, monthly: list[dict], funding_error: str | None, *, staged: bool) -> dict:
    short_row = next((i for i, row in enumerate(monthly) if row["projectedClosingCashWon"] < policy.floor), None)
    minimum = min(monthly, key=lambda row: row["projectedClosingCashWon"])
    maturities = 0 <= policy.maturity < len(monthly)
    draws = [{"month": row["month"], "principalWon": row["drawWon"]} for row in monthly if row["drawWon"]]
    requested = policy.first_shortfall
    outstanding = monthly[-1]["closingPrincipalWon"]
    if short_row is not None:
        if short_row < policy.earliest:
            funding_error = "shortfall_before_draw_availability"
        elif short_row >= policy.maturity:
            funding_error = funding_error or ("repayment_headroom_insufficient" if draws else "shortfall_not_before_maturity")
        else:
            funding_error = funding_error or "financing_cost_exceeds_cash_headroom"

    reason = funding_error
    if reason:
        status = "infeasible"
    elif not draws:
        status = "not_needed"
    elif maturities:
        status = "covered_through_maturity"
    else:
        status = "covered_through_horizon"
        reason = "maturity_outside_horizon" if policy.maturity_month is not None else "maturity_not_set"

    fee_total = sum(row["feeWon"] for row in monthly)
    interest_total = sum(row["interestWon"] for row in monthly)
    gross = sum(d["principalWon"] for d in draws)
    return {
        "status": status, "reason": reason, "strategy": "staged" if staged else "single",
        "minimumCashWon": policy.floor, "availableFromMonth": policy.available_from_month,
        "maturityMonth": policy.maturity_month, "annualInterestRatePct": float(policy.annual_pct),
        "upfrontFeeRatePct": float(policy.fee_pct),
        "firstShortfallMonth": monthly[requested]["month"] if requested is not None else None,
        "firstUncoveredMonth": monthly[short_row]["month"] if short_row is not None else None,
        "drawMonth": draws[0]["month"] if draws else None,
        "principalWon": gross if draws or status == "not_needed" else None,
        "minimumBaseCashWon": min(cash for _, cash in policy.balances),
        "minimumProjectedCashWon": minimum["projectedClosingCashWon"], "minimumProjectedCashMonth": minimum["month"],
        "maturityShortfallWon": max(0, policy.floor - monthly[policy.maturity]["projectedClosingCashWon"]) if maturities and draws else None,
        "endingOutstandingPrincipalWon": outstanding,
        "totalCashInterestWon": interest_total, "upfrontFeeWon": fee_total,
        "totalDrawnWon": gross, "peakOutstandingPrincipalWon": max(row["closingPrincipalWon"] for row in monthly),
        "drawCount": len(draws), "drawSchedule": draws, "totalFinancingCostWon": fee_total + interest_total,
        "scheduledPrincipalShortfallWon": sum(row["principalRepaymentGapWon"] for row in monthly),
        "totalRestrictedReserveUsedWon": sum(row["restrictedReservePaidWon"] for row in monthly),
        "hasSameMonthDrawAndRepayment": any(row["drawWon"] and row["principalRepaidWon"] for row in monthly),
        "monthly": monthly,
    }


def compare_pf_draw_strategies(
    monthly_balances: Sequence[tuple[str, int]],
    *,
    minimum_cash_won: int = 0,
    available_from_month: str | None = None,
    maturity_month: str | None = None,
    annual_interest_rate_pct: Decimal | int | float | str = 0,
    upfront_fee_rate_pct: Decimal | int | float | str = 0,
    interest_timing: str = "opening",
    repayment_schedule_won: Mapping[str, int] | None = None,
    restricted_balances: Mapping[str, int] | None = None,
) -> dict:
    """Compare a single draw in the first shortfall month and month-by-month draws.

    The staged policy fills each current-month gap. It is not an optimization
    over all schedules or permission to draw funds. Both policies share the
    same cash floor, cost timing and explicit pre-maturity principal schedule.
    Monthly balances are available cash after removing any restricted reserve.
    The model uses the supplied reserve only for principal. Interest and fees
    round cumulatively to whole won and the fee is assessed per actual draw.
    """
    policy = _comparison_policy(monthly_balances, minimum_cash_won, available_from_month, maturity_month,
                                annual_interest_rate_pct, upfront_fee_rate_pct, interest_timing,
                                repayment_schedule_won, restricted_balances)
    amount, failure = _single_draw_bound(policy)
    return {
        "singleDraw": _project_strategy(policy, staged=False, principal=amount, initial_reason=failure),
        "stagedDraw": _project_strategy(policy, staged=True),
        "interestTiming": interest_timing,
        "feeBasis": "drawn_principal",
        "repaymentMode": "scheduled_fixed_won" if policy.schedule else "maturity_bullet",
        "restrictedReserveBasis": "principal_only" if restricted_balances is not None else "not_separately_modeled",
        "repaymentSchedule": [
            {"month": policy.balances[index][0], "principalWon": amount}
            for index, amount in sorted(policy.schedule.items())
        ],
    }

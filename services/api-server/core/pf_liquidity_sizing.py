"""Size one incremental, indicative PF draw against a fixed monthly cash-flow run."""

from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import ceil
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
    if not monthly_balances:
        raise _invalid("달력 기준월이 연결된 월별 현금흐름이 필요합니다.")

    first_month = _month_number(monthly_balances[0][0])
    balances = []
    for index, (month, cash) in enumerate(monthly_balances):
        if _month_number(month) != first_month + index:
            raise _invalid("중복되거나 건너뛴 기준월 없이 연속된 월별 현금흐름이 필요합니다.")
        balances.append((month, _cash(cash, minimum=-MAX_AMOUNT_KRW)))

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

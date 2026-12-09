"""Project review workbook inputs, projected from an exact saved cash-flow run."""

from math import isclose, isfinite
from typing import Any


def _amount(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError("editable_cashflow_amount_missing")
    return value


def _bucket(row: dict, key: str) -> float:
    values = row.get(key)
    if not isinstance(values, dict):
        raise ValueError("editable_cashflow_category_missing")
    return sum(_amount(value) for value in values.values())


def _balance_matches(actual: float, expected: float) -> bool:
    return isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-4)


def editable_cashflow_inputs(run: dict) -> dict:
    """Validate receipt, expense and financing buckets against the stored balances."""
    result = run["resultSnapshot"]
    captured = result.get("sourceBasis") == "captured_workbook_cash_flow"
    monthly = result["monthlyCashFlow"]
    opening = _amount(monthly[0].get("beginningCash"))
    previous_end = opening
    pre_funding = 0
    periods = []
    for row in monthly:
        if not isinstance(row.get("period"), str) or not row["period"].strip():
            raise ValueError("editable_cashflow_period_missing")
        income, expense = row["cashIn"], row["cashOut"]
        drawn = _amount(income.get("totalPfDraw"))
        receipts = _bucket(income, "salesCollection")
        out = _amount(expense.get("totalCashOut"))
        other_in = sum(_bucket(row, key) for key in ("equityContribution", "otherFinancingInflow")) if captured else 0
        principal = _bucket(row, "loanRepayment") if captured else _amount(row["accounts"].get("repaymentReserveAccountOutflow"))
        other_out = sum(_bucket(row, key) for key in ("equityRecovery", "otherFinancingOutflow")) if captured else 0
        # The archived workbook defines operating payments as one verified amount.
        # Ordinary calculations expose a financial-cost component in the cost schedule.
        finance_cost = None if captured else _amount(expense.get("financialCost", 0))
        cash_cost = out if finance_cost is None else out - finance_cost
        net = receipts + drawn + other_in - cash_cost - (finance_cost or 0) - principal - other_out
        ending = _amount(row.get("endingCash"))
        pre_funding += receipts - out
        if not all((
            _balance_matches(receipts + drawn + other_in, _amount(income.get("totalCashIn"))),
            _balance_matches(net, _amount(row.get("netCashFlow"))),
            _balance_matches(opening if not periods else previous_end, _amount(row.get("beginningCash"))),
            _balance_matches(previous_end + net, ending),
            _balance_matches(pre_funding, _amount(row.get("cumulativeCashFlowBeforePfDraw"))),
        )):
            raise ValueError("editable_cashflow_reconciliation_failed")
        periods.append({
            "period": row["period"], "receiptsWon": receipts, "costWon": cash_cost, "financeCostWon": finance_cost,
            "loanDrawWon": drawn, "otherFundingInWon": other_in, "principalWon": principal, "otherFundingOutWon": other_out,
            "netWon": net, "closingWon": ending, "preFundingWon": pre_funding,
            "sourceLocator": row.get("sourceLocator"),
        })
        previous_end = ending
    return {
        "openingWon": opening, "capturedWorkbook": captured, "periods": periods,
        "periodBasis": result.get("periodBasis") or run["inputSnapshot"].get("periodBasis"),
    }

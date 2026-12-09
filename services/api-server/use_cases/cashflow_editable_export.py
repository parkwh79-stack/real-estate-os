"""Project review workbook inputs, projected from an exact saved cash-flow run."""

from math import isclose, isfinite
import re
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


def _captured_line_items(rows: list, container: str, bucket: str, totals: list) -> list[dict]:
    """Keep only identifiable source rows when the detail ties to every monthly total."""
    amounts_by_key: dict[str, list] = {}
    labels: dict[str, tuple[int, str]] = {}
    for index, row in enumerate(rows):
        values = row[container].get(bucket)
        if not isinstance(values, dict):
            return []
        try:
            subtotal = sum(_amount(value) for value in values.values())
        except ValueError:
            return []
        if not _balance_matches(subtotal, totals[index]):
            return []
        for key, amount in values.items():
            match = re.fullmatch(r"row_([1-9][0-9]{0,3})_(.+)", key) if isinstance(key, str) else None
            if match is None:
                return []
            if key not in amounts_by_key:
                if len(amounts_by_key) >= 256:
                    return []
                labels[key] = (int(match[1]), match[2])
                amounts_by_key[key] = [0] * len(rows)
            amounts_by_key[key][index] = amount
    return [
        {"key": key, "label": labels[key][1], "sourceRow": labels[key][0], "amountsWon": amounts_by_key[key]}
        for key in sorted(amounts_by_key, key=labels.__getitem__)
    ]


def _archived_source(run: dict, first_loc: dict) -> dict:
    captured = run["inputSnapshot"].get("capturedWorkbookCashFlow") or {}
    file_hash = captured.get("originalFileHash")
    name = captured.get("sourceName") or first_loc.get("sourceDocument")
    sheet = first_loc.get("sheetName")
    if (isinstance(file_hash, str) and re.fullmatch(r"[a-fA-F0-9]{64}", file_hash)
            and isinstance(name, str) and name.strip() and isinstance(sheet, str) and sheet.strip()):
        return {"archivedSource": {"name": name, "sheetName": sheet, "fileHash": file_hash}}
    return {}


def _captured_plan(run: dict) -> dict:
    snapshot = run["inputSnapshot"]
    source = (snapshot.get("capturedWorkbookCashFlow") or {}).get("businessDeclaredTotals") or {}
    declared = {}
    for target, key in (("declaredRevenueWon", "total_revenue"), ("declaredCostWon", "total_cost"),
                        ("declaredProfitWon", "development_profit")):
        value = source.get(key)
        if type(value) in {int, float} and isfinite(value) and abs(value) <= 9_007_199_254_740_991:
            declared[target] = value
    products = []
    mix = snapshot.get("productMix")
    for product in mix[:100] if isinstance(mix, list) else []:
        if not isinstance(product, dict):
            continue
        name, units, area = (product.get(key) for key in ("productName", "units", "exclusiveAreaSqm"))
        if not (isinstance(name, str) and name.strip() and type(units) in {int, float}
                and isfinite(units) and 0 < units <= 100_000 and units == int(units)):
            continue
        row = {"label": name, "units": int(units)}
        if type(area) in {int, float} and isfinite(area) and area > 0:
            row["exclusiveAreaSqm"] = area
        products.append(row)
    if products:
        declared["products"] = products
    return {"archivedPlan": declared} if declared else {}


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
    detail = {}
    if captured:
        for key, container, bucket, amount in (
            ("receiptBreakdown", "cashIn", "salesCollection", "receiptsWon"),
            ("costBreakdown", "cashOut", "sourceBreakdown", "costWon"),
        ):
            items = _captured_line_items(monthly, container, bucket, [period[amount] for period in periods])
            if items:
                detail[key] = items
        detail.update(_archived_source(run, monthly[0].get("sourceLocator") or {}))
        detail.update(_captured_plan(run))
    return {
        "openingWon": opening, "capturedWorkbook": captured, "periods": periods, **detail,
        "periodBasis": result.get("periodBasis") or run["inputSnapshot"].get("periodBasis"),
    }

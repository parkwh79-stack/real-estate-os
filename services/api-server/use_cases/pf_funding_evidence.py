"""Project a saved cash-flow run into auditable loan terms and funding uses."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import re
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from agents.sangbong_workbook_cash_flow import PROFILE_VERSION, SCALE, SHEET_NAME
from domains.feasibility.numeric import excel_round_int
from use_cases.cashflow_workbook_edits import ASSUMPTION, EDIT_KEY


_SALE = "sangbong-sale-feasibility"
_BUSINESS = "1. 사업수지"
_CATEGORIES = ("essential", "deferrable", "unclassified", "financing", "contingency")
_WON_LIMIT = 9_007_199_254_740_991
_ROW_KEY = re.compile(r"^row_(\d+)_(.+)$")
_MONTH = re.compile(r"^\d{4}-(?:0[1-9]|1[0-2])$")
_CELL = re.compile(r"^([A-Z]+)\d+$")
# Workbook-specific rows refer to validated leaf cash movements, never
# subtotal/control rows. Local design/tax items remain planned expenses.
_SALE_LEAVES = {
    "essential": {141, 142, 143, 151, 152, 154, 155, 158, 159, 160, 161, 162, 163,
                  164, 185, 186, 187, 188, 189, 190, 191},
    "deferrable": {156, 169},
    "contingency": {183},
    "financing": {170, *range(194, 207), *range(208, 216)},
}
_SALE_CATEGORY = {row: group for group, rows in _SALE_LEAVES.items() for row in rows}
_SALE_COST_ROWS = {*range(141, 147), 151, *range(152, 157), *range(158, 165),
                    *range(166, 176), *range(177, 184), *range(185, 193),
                    *range(194, 207), *range(208, 216)}
_TYPED = {
    "landCost": ("essential", "토지비"),
    "constructionCost": ("essential", "공사비"),
    "financialCost": ("financing", "금융비용"),
    "otherCost": ("unclassified", "기타 지급"),
}
_MAIN_COSTS = (194, 195, 196, 197, 203)


def _won(value, scale=1):
    if type(value) not in {int, float} or not 0 <= abs(value) <= _WON_LIMIT:
        return None
    amount = excel_round_int(Decimal(str(value)) * scale)
    return amount if abs(amount) <= _WON_LIMIT else None


def _rate(value):
    if type(value) not in {int, float} or not 0 <= value <= 1:
        return None
    return format((Decimal(str(value)) * 100).normalize(), "f")


def _locator(capture, sheet, cell):
    return {
        "documentName": capture.get("sourceName"),
        "documentSha256": capture.get("originalFileHash"),
        "sheetName": sheet,
        "cell": cell,
    }


def _source_columns(capture, monthly):
    checks = capture.get("periodChecks") or []
    if len(checks) != len(monthly):
        return None
    columns = {}
    for check, row in zip(checks, monthly, strict=True):
        source = row.get("sourceLocator") or {}
        month = row.get("period")
        found = _CELL.fullmatch(str(check.get("balanceCell") or ""))
        if (not isinstance(month, str) or not _MONTH.fullmatch(month) or month in columns
                or not found or source.get("sheetName") != SHEET_NAME
                or source.get("transactionRowPolicy") != PROFILE_VERSION
                or check.get("passed") is not True or check.get("cumulativePassed") is not True):
            return None
        columns[month] = found[1]
    return columns


def _cost_uses(anchor, monthly, capture, sale_columns):
    totals = defaultdict(lambda: [0, 0])
    paid = 0
    captured = anchor["resultSnapshot"].get("sourceBasis") == "captured_workbook_cash_flow"
    # Stored source rows are leaf references; budget subtotals never feed this
    # table. A reviewed workbook aggregate loses the item-level distinction.
    for row in monthly:
        out = row.get("cashOut") or {}
        recorded = _won(out.get("totalCashOut"))
        if recorded is None:
            continue
        paid += recorded
        if captured:
            for key, value in (out.get("sourceBreakdown") or {}).items():
                totals[key][0] += _won(value) or 0
            if sale_columns:
                for key, value in ((row.get("cashIn") or {}).get("salesCollection") or {}).items():
                    if (match := _ROW_KEY.fullmatch(key)) and int(match[1]) in _SALE_COST_ROWS:
                        totals[key][1] += _won(value) or 0
        else:
            for key in _TYPED:
                value = _won(out.get(key))
                if value is not None:
                    totals[key][0 if value >= 0 else 1] += abs(value)
    items = []
    notices = (anchor["inputSnapshot"].get("statutoryCostSelection") or {}).get("capturedWorkbookOverlay") or {}
    applied_notices = {
        "statutory_notice:" + name
        for row in notices.get("insertions") or [] for name in row.get("sourceBreakdown") or {}
    }
    category_totals = {key: 0 for key in _CATEGORIES}
    for key, (gross, refunds) in totals.items():
        if not (gross or refunds):
            continue
        item_locator = {"calculationRunId": anchor.get("calculationRunId")}
        category, label = ("unclassified", "월별 기타 지급")
        if not captured and key in _TYPED:
            category, label = _TYPED[key]
        elif sale_columns and (match := _ROW_KEY.fullmatch(key)):
            line = int(match[1])
            category, label = _SALE_CATEGORY.get(line, "unclassified"), match[2]
            columns = list(sale_columns.values())
            item_locator.update(_locator(capture, SHEET_NAME, f"{columns[0]}{line}:{columns[-1]}{line}"))
        elif key in applied_notices:
            category, label = "essential", key.split(":", 1)[1]
        elif key == ASSUMPTION:
            label = "수정 Excel 지급 합계"
        elif (match := _ROW_KEY.fullmatch(key)):
            label = match[2]
        category_totals[category] += gross
        items.append({
            "category": category, "label": label, "grossPaymentsWon": gross,
            "refundsWon": refunds, "netPaymentsWon": gross - refunds,
            "sourceLocator": item_locator,
        })
    # Rounding and any amounts with no supported typed component remain
    # visible. They do not become essential-cost evidence by subtraction.
    classified_payments = sum(category_totals.values())
    rounding_residual = paid - classified_payments if captured else paid - sum(
        item["netPaymentsWon"] for item in items
    )
    if rounding_residual:
        category_totals["unclassified"] += rounding_residual
        items.append({
            "category": "unclassified", "label": "분류되지 않은 지급 또는 원 단위 대사",
            "grossPaymentsWon": rounding_residual, "refundsWon": 0,
            "netPaymentsWon": rounding_residual,
            "sourceLocator": {"calculationRunId": anchor.get("calculationRunId")},
        })
    refund_total = sum(item["refundsWon"] for item in items)
    return {
        "basis": "source_transaction_rows" if sale_columns else "saved_typed_expenses" if not captured else "unclassified_cash_payments",
        "status": "classification_review_required" if category_totals["unclassified"] else "classified_plan",
        "totalPaymentsWon": sum(category_totals.values()),
        "refundsWon": refund_total,
        "netPaymentsWon": sum(category_totals.values()) - refund_total,
        "categoryTotalsWon": category_totals,
        "items": items,
        "notes": [
            "필수 사업비는 현금흐름에 표시된 사업 실행 비용 분류입니다. 부담금 적용·최종 대출 인정 여부는 별도 검토합니다.",
            "이연 검토와 미분류 비용도 월별 지급 계획에 유지합니다. 추가 최소보유액은 지급 사업비에 중복 합산하지 않습니다.",
            "대출 원금 인출·상환은 사업비에서 제외하고, 실제 이자·수수료와 사업비 예비비를 별도 구분합니다.",
        ],
    }


def _empty_terms():
    return {
        "status": "missing", "annualInterestRatePct": None, "feeItems": [],
        "statedTenorMonths": None, "repaymentItems": [], "lastRepaymentMonth": None, "notes": [],
    }


def _saved_terms(anchor, stage):
    inputs = anchor.get("inputSnapshot") or {}
    rows = [
        raw for raw in inputs.get("pfStructure") or []
        if ((raw.get("priority") or raw.get("name")) == "bridge" if stage == "bridge"
            else (raw.get("priority") or raw.get("name")) in ("senior", "mezzanine", "junior", "other"))
    ]
    terms = _empty_terms()
    if len(rows) != 1:
        if rows:
            terms["notes"].append("복수 대출 트랜치의 금리와 수수료를 단일 조건으로 합치지 않았습니다.")
        return terms
    tranche = rows[0]
    locator = tranche.get("sourceLocator") or {
        "calculationRunId": anchor.get("calculationRunId"), "trancheId": tranche.get("trancheId"),
    }
    state = "saved_analysis_inputs"
    interest = _rate(tranche.get("interestRate"))
    rate = _rate(tranche.get("feeRate"))
    maturity = tranche.get("maturityMonths")
    terms.update(
        status=state,
        annualInterestRatePct={"value": interest, "status": state, "sourceLocator": locator}
        if interest is not None else None,
        statedTenorMonths={"value": maturity, "status": state, "sourceLocator": locator}
        if type(maturity) is int and maturity > 0 else None,
        repaymentSource=tranche.get("repaymentSource"),
    )
    if rate is not None:
        policy = inputs.get("monthlyFinancing") or {}
        commitment = policy.get("feeBasis") == "committed_limit_first_draw"
        terms["feeItems"].append({
            "label": "저장 대출 수수료", "ratePct": rate, "basis": "committed_principal" if commitment else "unknown",
            "status": state, "sourceLocator": locator, "usableForModel": commitment,
        })
    terms["notes"].append("현금흐름에 저장된 분석 입력이며, 실행 약정과 납부일은 별도 확인합니다.")
    return terms


def _workbook_values(content, capture, columns):
    if not content or sha256(content).hexdigest() != capture.get("originalFileHash"):
        return None
    try:
        workbook = load_workbook(BytesIO(content), data_only=True, read_only=True, keep_links=False)
        try:
            if not {_BUSINESS, SHEET_NAME}.issubset(workbook.sheetnames):
                return None
            model = list(workbook[_BUSINESS].iter_rows(min_row=1, max_row=134, max_col=46, values_only=True))
            flow = list(workbook[SHEET_NAME].iter_rows(min_row=1, max_row=240, max_col=256, values_only=True))
            dates = {get_column_letter(i): (i - 1, value.isoformat()[:7])
                     for i, value in enumerate(flow[7], 1) if isinstance(value, date)}
            if not all(dates.get(column, (None, None))[1] == month for month, column in columns.items()):
                return None
            return model, flow, {month: dates[column][0] for month, column in columns.items()}
        finally:
            workbook.close()
    except (InvalidFileException, BadZipFile, OSError, ValueError, IndexError, KeyError):
        return None


def _sangbong_terms(capture, columns, model, flow, indexes, stage):
    state = "workbook_plan"
    is_main = stage == "main_pf"
    terms = _empty_terms()
    terms["status"] = state
    rate = _rate(model[6 if is_main else 13][38])  # AM7 or AM14
    cell = "AM7" if is_main else "AM14"
    cash_cell = "F229" if is_main else "F107"
    cash_rate = _rate(flow[228 if is_main else 106][5])
    if rate is not None and rate == cash_rate:
        terms["annualInterestRatePct"] = {
            "value": rate, "status": state, "sourceLocator": _locator(capture, _BUSINESS, cell),
            "calculationLocator": _locator(capture, SHEET_NAME, cash_cell),
            "interestBasis": "closing_principal_monthly" if is_main else "bridge_original_formula",
        }
    maturity = _won(model[18][10]) if is_main else None
    if maturity and 0 < maturity <= 600:
        terms["statedTenorMonths"] = {"value": maturity, "status": state, "sourceLocator": _locator(capture, _BUSINESS, "K19")}

    for row, cash_row, label in (
        ((126, 197, "PF 취급수수료"), (132, 203, "PF 금융주선수수료")) if is_main
        else ((134, 205, "브릿지대출 수수료"),)
    ):
        rate = _rate(model[row - 1][23])
        basis = _won(model[row - 1][16], 1000)
        budget = _won(model[row - 1][10], 1000)
        if rate is None:
            continue
        payments = [
            {"month": month, "amountWon": amount, "sourceLocator": _locator(capture, SHEET_NAME, f"{columns[month]}{cash_row}")}
            for month, i in indexes.items() if (amount := _won(flow[cash_row - 1][i], SCALE))
        ]
        terms["feeItems"].append({
            "label": label, "ratePct": rate, "basis": "committed_principal" if is_main else "unconfirmed",
            "plannedBasisWon": basis, "plannedAmountWon": budget,
            "plannedPaymentMonth": payments[0]["month"] if len(payments) == 1 else None,
            "paymentItems": payments, "status": state, "usableForModel": is_main and bool(basis and budget),
            "sourceLocator": _locator(capture, _BUSINESS, f"X{row}"),
            "basisLocator": _locator(capture, _BUSINESS, f"Q{row}"),
        })
    terms["plannedDrawItems"] = [
        {"month": month, "amountWon": amount,
         "sourceLocator": _locator(capture, SHEET_NAME, f"{columns[month]}{row}")}
        for month, i in indexes.items()
        for row in ((116,) if is_main else (97, 98, 99))
        if (amount := _won(flow[row - 1][i], SCALE))
    ]
    for month, i in indexes.items():
        for row in ((221,) if is_main else (101, 102, 103, 207, 223)):
            if amount := _won(flow[row - 1][i], SCALE):
                terms["repaymentItems"].append({
                    "month": month, "amountWon": amount,
                    "sourceLocator": _locator(capture, SHEET_NAME, f"{columns[month]}{row}"),
                })
    terms["lastRepaymentMonth"] = terms["repaymentItems"][-1]["month"] if terms["repaymentItems"] else None
    terms["notes"] = [
        "원본 Excel 사업계획 기재 조건입니다. 금리·수수료의 실제 약정, 선행조건 및 상환 우선순위는 미확인입니다.",
        "원본 이자, 수수료 납부 시점과 원금 상환 순서를 비교 모형의 가정과 각각 확인합니다.",
    ]
    if is_main:
        terms["notes"].extend([
            "원본 표시 만기 개월과 마지막 계획 상환월은 다른 기준입니다. 실제 약정일을 별도 확인합니다.",
            "PF 보증수수료는 별도 사업 지출로 유지합니다. 보증약정과 대출 변경에 따른 재산정 기준은 확인이 필요합니다.",
        ])
    else:
        terms["notes"].append("원본 브리지 수수료율 셀의 지급 여부와 산정기준은 미확인입니다.")
    return terms


def _sangbong_accounts(capture, columns, flow, indexes):
    operating = {month: _won(flow[219][i], SCALE) for month, i in indexes.items()}
    reserve = {month: _won(flow[225][i], SCALE) for month, i in indexes.items()}
    reconstructions = []
    if any(value is None for value in operating.values()):
        return None
    previous = None
    for month, i in indexes.items():
        if reserve[month] is None:
            total = _won(flow[239][i], SCALE)
            if (previous is None or total is None or _won(flow[137][i], SCALE) != 0
                    or any(flow[row - 1][i] not in (None, 0) for row in (221, 222, 223))
                    or abs(total - operating[month] - previous) > 1):
                return None
            reserve[month] = previous
            reconstructions.append({
                "month": month, "valueWon": previous,
                "reason": "당월 적립 유입과 상환이 없고 합계 잔액과 운영 잔액의 차이가 전월 적립 잔액과 일치합니다.",
                "sourceLocator": _locator(capture, SHEET_NAME, f"{columns[month]}220:{columns[month]}240"),
            })
        previous = reserve[month]
    minimum_month = min(operating, key=operating.get)
    first_negative = next((month for month, cash in operating.items() if cash < 0), None)
    retention = _rate(flow[137][5])  # F138, designated debt reserve share of collections
    return {
        "status": "workbook_plan", "scope": "archived_plan_accounts",
        "minimumOperatingCashWon": operating[minimum_month], "minimumOperatingMonth": minimum_month,
        "firstOperatingShortfallMonth": first_negative,
        "firstOperatingShortfallWon": operating[first_negative] if first_negative else 0,
        "minimumRestrictedReserveWon": min(reserve.values()), "reserveCollectionAllocationPct": retention,
        "minimumSourceLocator": _locator(capture, SHEET_NAME, f"{columns[minimum_month]}220"),
        "reserveAllocationLocator": _locator(capture, SHEET_NAME, "F138") if retention is not None else None,
        "debtReserveClosingByMonth": reserve, "reserveReconstructionItems": reconstructions,
    }


def _reconciled_costs(monthly, flow, indexes):
    """Remove only the unchanged, separately evidenced main PF cost rows."""
    amounts = {}
    for item in monthly:
        month = item["period"]
        if month not in indexes:
            return {}
        i = indexes[month]
        values = (item.get("cashOut") or {}).get("sourceBreakdown") or {}
        if ASSUMPTION in values:
            return {}
        subtotal = {"interestWon": 0, "feeWon": 0}
        for row in _MAIN_COSTS:
            raw = flow[row - 1][i]
            archived = _won(raw, SCALE) if raw is not None else 0
            observed = sum((_won(value) or 0) for key, value in values.items() if key.startswith(f"row_{row}_"))
            if archived != observed:
                return {}
            subtotal["interestWon" if row <= 196 else "feeWon"] += observed
        amounts[month] = subtotal
    return amounts


def build_pf_funding_evidence(anchor, *, stage, basis_mode, archived_workbook=None):
    result = anchor.get("resultSnapshot") or {}
    monthly = result.get("monthlyCashFlow") or []
    snapshot = anchor.get("inputSnapshot") or {}
    capture = snapshot.get("capturedWorkbookCashFlow") or {}
    sale = result.get("sourceBasis") == "captured_workbook_cash_flow" and capture.get("sourceProfile") == _SALE
    columns = _source_columns(capture, monthly) if sale else None
    cost_uses = _cost_uses(anchor, monthly, capture, columns)
    # Original evidence may be displayed even when a later cash-flow overlay
    # changed the payment or sales allocation. It can no longer be reused as
    # a calculation input in that case. Opening cash is a separate increment.
    capture_changed = any(change.get("field") != "openingWon"
                          for edit in snapshot.get(EDIT_KEY) or [] for change in edit.get("changes") or [])
    capture_changed |= any(
        (snapshot.get(key) or {}).get("capturedWorkbookOverlay") is not None
        for key in ("approvedSalePriceSelection", "statutoryCostSelection")
    )
    parsed = _workbook_values(archived_workbook, capture, columns) if columns else None
    terms = _saved_terms(anchor, stage)
    accounts = None
    reserve = {}
    source_repayments = {}
    replaceable_costs = {}
    missing = []
    if parsed:
        model, flow, indexes = parsed
        terms = _sangbong_terms(capture, columns, model, flow, indexes, stage)
        accounts = _sangbong_accounts(capture, columns, flow, indexes)
        if not capture_changed and accounts is not None:
            reserve = accounts["debtReserveClosingByMonth"]
        if stage == "main_pf" and basis_mode == "replace_planned_pf" and not capture_changed:
            replaceable_costs = _reconciled_costs(monthly, flow, indexes)
            source_repayments = {month: _won(flow[220][i], SCALE) or 0 for month, i in indexes.items()}
    elif sale:
        missing.append("일치하는 보관 원본에서 금융조건 셀과 계좌 분리를 재확인해야 합니다.")
    if not terms.get("annualInterestRatePct"):
        missing.append("연 금리 근거 미확인")
    if not any(fee.get("usableForModel") for fee in terms["feeItems"]):
        missing.append("수수료율 적용 기준 또는 납부 조건 미확인")
    if not terms.get("repaymentItems"):
        missing.append("약정 원금 상환일정 미확인")
    if terms["status"] == "workbook_plan":
        missing.append("원본 계획과 일치하는 실제 약정·인출 선행조건 및 회수 순위 미확인")
    if capture_changed:
        missing.append("수금·비용·조달 수정으로 원본 계좌 배분을 그대로 적용할 수 없습니다.")
    return {
        "sourceTerms": terms, "costUses": cost_uses, "missing": missing,
        "sourceOperatingLiquidity": accounts,
        "debtReserveClosingByMonth": reserve, "plannedPfRepaymentByMonth": source_repayments,
        "replaceableFinanceCostsByMonth": replaceable_costs,
    }

"""Read-only projection of a single stored calculation into the project pro forma."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
from math import isfinite
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from agents.sangbong_workbook_profile import BUSINESS, PROFILES
from domains.feasibility.numeric import excel_round_int
from use_cases.cash_flow_comparison import run_issues, run_summary
from use_cases.cashflow_editable_export import editable_cashflow_inputs

_SCHEMA = "realytics-integrated-feasibility-v1"
_CAPTURED = "captured_workbook_cash_flow"
_SAFE_WON = 9_007_199_254_740_991
_COSTS = {
    "sale": (
        (69, 75, "land", "토지비 및 부대비"), (76, 77, "building", "건축공사비"),
        (78, 84, "works", "공사 부대비"), (85, 92, "design", "설계·감리·용역"),
        (93, 104, "sales", "분양·홍보비"), (105, 113, "management", "시행·관리·예비비"),
        (114, 122, "dues", "제세공과금"), (123, 145, "finance", "금융비용"),
    ),
    "rental": (
        (52, 58, "land", "토지비 및 부대비"), (59, 60, "building", "건축공사비"),
        (61, 67, "works", "공사 부대비"), (68, 75, "design", "설계·감리·용역"),
        (76, 86, "sales", "분양·홍보·예비비"), (87, 94, "management", "시행·관리비"),
        (95, 102, "rental", "임대운영비"), (103, 110, "dues", "제세공과금"),
        (111, 133, "finance", "금융비용"),
    ),
}
_HOUSING = {
    "sale": ((23, 28, "아파트 분양 소계"), (29, 35, "발코니 확장 소계"),
             (36, 38, "원본 기타 분양 소계"), (39, 41, "원본 기타 분양 소계"),
             (42, 45, "기타 발코니 소계")),
    "rental": ((23, 25, "임대보증금 소계"), (26, 29, "임대보증금 증액 소계"),
               (30, 32, "임대료 소계"), (33, 35, "분양전환 순대금 소계")),
}


def _number(value):
    return value if type(value) in {int, float} and abs(value) <= _SAFE_WON and isfinite(value) else None


def _won(value, *, source_thousand: bool = False):
    value = _number(value)
    if value is None:
        return None
    try:
        won = excel_round_int(Decimal(str(value)) * (1000 if source_thousand else 1))
    except (ValueError, InvalidOperation, OverflowError):
        return None
    return won if abs(won) <= _SAFE_WON else None


def _text(value) -> str:
    return " ".join(value.split())[:180] if isinstance(value, str) else ""


def _total(key: str, amount: int | None, *, sources=(), subtract=False, source: dict | None = None) -> dict:
    total = {"key": key, "amountWon": amount, **({"source": source} if source else {})}
    if any(row.get("unavailableReason") or (row["amountWon"] is None and not row.get("source")) for row in sources):
        return total
    operands = [row for row in sources if row["amountWon"] is not None]
    if amount is None or not operands or (subtract and len(operands) != 2):
        return total
    computed = operands[0]["amountWon"] - operands[1]["amountWon"] if subtract else sum(row["amountWon"] for row in operands)
    if computed == amount:
        total["subtractOf" if subtract else "sumOf"] = [row["key"] for row in operands]
    else:
        total["differenceWon"] = amount - computed
    return total


def _section(key: str, title: str, groups: list[dict], total: dict) -> dict:
    return {"key": key, "title": title, "groups": groups, "total": total}


def _cash_outline(run: dict, periods: list[dict] | None) -> dict:
    timing = run_summary(run)["period"]
    months = (run["resultSnapshot"].get("monthlyCashFlow") or [])
    outline = {"periodCount": timing["rowCount"], "baseMonth": timing["baseMonth"], "periodAxis": timing["axis"]}
    if timing["axis"] == "calendar" and months:
        outline["lastMonth"] = months[-1].get("period")
    try:
        periods = periods if periods is not None else editable_cashflow_inputs(run)["periods"]
    except (ValueError, KeyError, IndexError, AttributeError, TypeError, OverflowError):
        return outline
    if not periods:
        return outline
    for name, amount in (
        ("totalReceiptsWon", sum(p["receiptsWon"] for p in periods)),
        ("totalPaymentsWon", sum(p["costWon"] + (p["financeCostWon"] or 0) for p in periods)),
        ("totalDrawWon", sum(p["loanDrawWon"] for p in periods)),
        ("totalRepaymentWon", sum(p["principalWon"] for p in periods)),
        ("endingCashWon", periods[-1]["closingWon"]),
        ("peakFundingNeedWon", max(0, -min(p["preFundingWon"] for p in periods))),
    ):
        outline[name] = _won(amount)
    return outline


def _source_table(content: bytes, capture: dict, variant: str):
    if not content or not isinstance(capture.get("originalFileHash"), str):
        return None
    if sha256(content).hexdigest() != capture["originalFileHash"]:
        return None
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True, keep_links=False)
    try:
        if BUSINESS not in workbook.sheetnames:
            return None
        sheet = workbook[BUSINESS]
        rows = dict(enumerate(sheet.iter_rows(min_row=3, max_row=149 if variant == "sale" else 135,
                                               max_col=45), 3))
        expected = "아파트분양가" if variant == "sale" else "아파트임대보증금"
        if ("천원" not in _text(rows[3][44].value) or "".join(_text(rows[22][10].value).split()) != "금액"
                or "".join(_text(rows[23][4].value).split()) != expected):
            return None
        return rows
    finally:
        workbook.close()


def _archive_sections(content: bytes, capture: dict, snapshot: dict, variant: str) -> list[dict] | None:
    try:
        cells = _source_table(content, capture, variant)
    except (BadZipFile, InvalidFileException, OSError, KeyError, ValueError):
        return None
    if cells is None:
        return None
    source_hash = capture["originalFileHash"]
    declared = capture.get("businessDeclaredTotals") or {}
    revenue_row, cost_row, profit_row = (68, 146, 147) if variant == "sale" else (51, 134, 135)

    def cell(row, column=10):
        return cells[row][column]

    def amount(row, column=10):
        return _won(cell(row, column).value, source_thousand=True)

    anchors = ((revenue_row, "total_revenue"), (cost_row, "total_cost"), (profit_row, "development_profit"))
    if any(amount(row) is None or amount(row) != _won(declared.get(field)) for row, field in anchors):
        return None

    def locator(row):
        return {"sheetName": BUSINESS, "cell": f"K{row}", "fileHash": source_hash}

    def row_total(row, operands=(), *, subtract=False):
        return _total(f"row_{row}", amount(row), sources=operands, subtract=subtract, source=locator(row))

    products = {p.get("productId"): p for p in (snapshot.get("productMix") or []) if isinstance(p, dict)}

    def leaf(row, *, fallback="", kind="detail"):
        columns = cells[row]
        label = " · ".join(item for item in (_text(columns[4].value), _text(columns[7].value)) if item)
        price_basis = {}
        if variant == "sale" and 23 <= row <= 27:
            product = _text(products.get(f"source_product_{row + 2}", {}).get("productName"))
            if product:
                label = product
            area, units, price = _number(columns[16].value), _number(columns[20].value), amount(row, 23)
            if area is not None and units is not None and price is not None:
                price_basis = {"quantity": units, "quantityUnit": "세대", "unitPriceWon": price, "areaPy": area,
                               "unitPriceBasis": "공급면적 평당", "basisCells": f"Q{row}, U{row}, X{row}"}
        if not label and amount(row) is None and cell(row).data_type != "e":
            return None
        ratio_cell = cell(row, 14)
        ratio = _number(ratio_cell.value) if "%" in str(ratio_cell.number_format) else None
        return {"key": f"row_{row}", "label": label or fallback or f"원본 항목 {row}행", "kind": kind,
                "amountWon": amount(row), "source": locator(row), **price_basis,
                **({"ratio": ratio} if ratio is not None else {}),
                **({"unavailableReason": "original_error"} if cell(row).data_type == "e" else {})}

    def block(start, end, *, fallback="", kind="detail"):
        return [item for row in range(start, end + 1)
                if (item := leaf(row, fallback=f"{fallback} {row - start + 1}" if fallback else "", kind=kind))]

    housing_lines, housing_totals = [], []
    for start, subtotal, label in _HOUSING[variant]:
        lines = block(start, subtotal - 1, fallback=label.replace(" 소계", ""))
        stored = row_total(subtotal, lines)
        housing_lines.extend([*lines, {**stored, "label": label, "kind": "subtotal"}])
        housing_totals.append(stored)
    private_total = row_total(46 if variant == "sale" else 36, housing_totals)
    public_start, public_end, public_subtotal = (47, 48, 53) if variant == "sale" else (37, 38, 43)
    public = block(public_start, public_end, fallback="공공주택")
    market_start, market_end, market_subtotal = (61, 66, 67) if variant == "sale" else (44, 49, 50)
    market = block(market_start, market_end, fallback="근린시설")
    revenue_groups = [
        {"key": "housing", "label": "공동주택", "lines": housing_lines, "total": private_total,
         **({"note": "보증금과 전환 정산을 포함한 원본 계획 기준입니다. 월별 현금흐름에서는 보증금을 조달로 구분합니다."}
            if variant == "rental" else {})},
        {"key": "public", "label": "공공주택 매각", "lines": public, "total": row_total(public_subtotal, public)},
        {"key": "commercial", "label": "근린시설", "lines": market, "total": row_total(market_subtotal, market)},
    ]
    if variant == "sale":
        revenue_groups.insert(2, {"key": "office_reference", "label": "섹션오피스 참고",
                                  "includeInSectionTotal": False, "lines": block(54, 59, fallback="섹션오피스", kind="reference"),
                                  "total": row_total(60)})
    revenue_total = row_total(revenue_row, [g["total"] for g in revenue_groups if g.get("includeInSectionTotal", True)])
    cost_groups = []
    for start, subtotal, key, label in _COSTS[variant]:
        lines = block(start, subtotal - 1)
        cost_groups.append({"key": key, "label": label, "lines": lines, "total": row_total(subtotal, lines)})
    cost_total = row_total(cost_row, [group["total"] for group in cost_groups])
    profit_total = row_total(profit_row, [revenue_total, cost_total], subtract=True)
    adjustments = []
    if variant == "sale":
        vat = leaf(148, fallback="부가세 불공제", kind="reference")
        if vat:
            adjustments.append(vat)
            adjustments.append({**row_total(149, [profit_total, vat], subtract=True),
                                "label": "매출이익(세전)", "kind": "reference"})
    return [
        _section("revenue", "수입", revenue_groups, revenue_total),
        _section("cost", "지출", cost_groups, cost_total),
        _section("profit", "경상이익(세전)", (
            [{"key": "tax_adjustment", "label": "부가세 조정", "lines": adjustments,
              "includeInSectionTotal": False, "total": _total("tax_adjustment_reference", None)}]
            if adjustments else []
        ), profit_total),
    ]


def _snapshot_sections(snapshot: dict, result: dict, capture: dict | None) -> list[dict]:
    parts = snapshot.get("sourcesAndUses") or {}
    revenue, cost = (parts.get(key) or {} for key in ("revenue", "cost"))
    declared = (capture or {}).get("businessDeclaredTotals") or {}
    summary = result["summary"]

    def budget_lines(kind, values, keys):
        return [{"key": kind + "_" + field, "label": label, "amountWon": _won(values.get(field))}
                for field, label in keys]

    cost_lines = budget_lines("budget", cost, (
        ("landCost", "토지비"), ("directConstructionCost", "공사비"),
        ("otherCost", "기타 사업비"), ("financialCost", "금융비"),
    ))
    revenue_lines = [] if capture else budget_lines("budget", revenue, (
        ("totalSalesRevenue", "분양·매각 수입"), ("otherRevenue", "기타 영업수입"),
    ))
    if capture:
        revenue_amount, cost_amount, profit_amount = (_won(declared.get(key)) for key in (
            "total_revenue", "total_cost", "development_profit",
        ))
    else:
        revenue_amount, cost_amount = (_won(summary.get(key)) for key in ("totalRevenue", "totalProjectCost"))
        profit_amount = revenue_amount - cost_amount if revenue_amount is not None and cost_amount is not None else None

    def line_group(key, title, lines, amount):
        return [{"key": key, "label": title, "lines": lines,
                 "total": _total(key + "_subtotal", amount, sources=lines)}] if lines else []

    income = _total("statement_revenue", revenue_amount)
    outgoings = _total("statement_cost", cost_amount)
    income_groups = line_group("saved_revenue", "저장 수입 항목", revenue_lines, revenue_amount)
    cost_groups = line_group("saved_cost", "저장 사업비 항목", cost_lines, cost_amount)
    if income_groups:
        income = _total("statement_revenue", revenue_amount, sources=[income_groups[0]["total"]])
    if cost_groups:
        outgoings = _total("statement_cost", cost_amount, sources=[cost_groups[0]["total"]])
    return [
        _section("revenue", "수입", income_groups, income),
        _section("cost", "지출", cost_groups, outgoings),
        _section("profit", "경상이익(세전)" if capture else "수입·사업비 차이", [],
                 _total("statement_profit", profit_amount, sources=[income, outgoings], subtract=True)),
    ]


def _assumptions(snapshot: dict) -> list[dict]:
    project = snapshot.get("project") or {}
    schedule = snapshot.get("schedule") or {}
    items = []
    name = _text(project.get("projectName"))
    if name:
        items.append({"label": "사업명", "value": name})
    for key, label in (("landAreaSqm", "대지면적"), ("grossFloorAreaSqm", "연면적")):
        value = _number(project.get(key))
        if value is not None and value > 0:
            items.append({"label": label, "value": value, "unit": "㎡"})
    for key, label in (("construction_start", "착공 계획"), ("completion", "준공 계획"), ("occupancy", "입주 계획")):
        event = schedule.get(key)
        day = _text(event.get("plannedDate") if isinstance(event, dict) else event)
        if day:
            items.append({"label": label, "value": day})
    return items


def build_integrated_feasibility_statement(
    run: dict, *, archived_workbook: bytes | None = None, periods: list[dict] | None = None,
) -> dict | None:
    """Keep the original budget and the saved monthly cash series separately traceable."""
    if run_issues(run):
        return None
    snapshot, result = run["inputSnapshot"], run["resultSnapshot"]
    run_id = run.get("calculationRunId")
    hash_value = run.get("financialInputHash") or snapshot.get("financialInputHash")
    if not isinstance(run_id, str) or not run_id or not hash_value:
        return None
    capture = snapshot.get("capturedWorkbookCashFlow") if result.get("sourceBasis") == _CAPTURED else None
    capture = capture if isinstance(capture, dict) else None
    sections, source = None, None
    if capture:
        profile = capture.get("sourceProfile")
        variant = next((kind for kind, name in PROFILES.items() if name == profile), None)
        if archived_workbook and variant:
            sections = _archive_sections(archived_workbook, capture, snapshot, variant)
        if sections:
            source = {"sheetName": BUSINESS, "name": _text(capture.get("sourceName")),
                      "fileHash": capture["originalFileHash"], "unit": "KRW_THOUSAND", "profile": profile}
    return {
        "schemaVersion": _SCHEMA, "calculationRunId": run_id, "financialInputHash": hash_value, "unit": "KRW",
        "basis": "archived_plan" if capture else "calculation_budget",
        "detailStatus": "archived_verified" if sections else "saved_summary" if capture else "saved_budget",
        **({"source": source} if source else {}),
        "assumptions": _assumptions(snapshot),
        "sections": sections or _snapshot_sections(snapshot, result, capture),
        "cashFlow": _cash_outline(run, periods),
    }

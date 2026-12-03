"""Comparable price review from recorded and located evidence."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from statistics import median
from typing import Any, Iterable

from agents.marketability_agent import MARKET_AREA_DEFAULTS, PRODUCT_TYPE_ALIASES
from core.calculations import py_to_sqm, sqm_to_py

_MAX_AGE_MONTHS = 24
_AREA_TOLERANCE_RATIO = 0.2
_MIN_CASE_COUNT = 3
_AREA_FIELDS = {
    "exclusive": "exclusiveArea", "supply": "supplyArea", "contract": "contractArea",
    "gross": "grossArea", "land": "landArea",
}
_GROUPS = ("presaleOffers", "presales", "transactions")
_DOCUMENT_PROVIDERS = {
    "developer": "developer", "시행사": "developer", "sponsor": "developer",
    "sales_agent": "sales_agent", "매각주관사": "sales_agent", "매각 주관사": "sales_agent",
}


def _positive(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(str(raw).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return value if 0 < value < 1e16 else None


def _items(source: Any) -> list[dict]:
    return [row for row in source if isinstance(row, dict)] if isinstance(source, list) else []


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _product_type(row: dict, default: Any = None) -> str | None:
    raw = str(row.get("productType") or row.get("asset_type") or default or "").strip().lower()
    raw = {"아파트": "apartment", "오피스텔": "officetel", "상가": "commercial",
           "지식산업센터": "knowledge_industry_center"}.get(raw, raw)
    result = PRODUCT_TYPE_ALIASES.get(raw, raw)
    return result if result in MARKET_AREA_DEFAULTS else None


def _month_window(raw: Any, as_of: date) -> str | None:
    if not isinstance(raw, str):
        return None
    try:
        if len(raw) == 7:
            stamp = date.fromisoformat(raw + "-01")
        elif len(raw) >= 10:
            stamp = date.fromisoformat(raw[:10])
        else:
            return None
    except ValueError:
        return None
    age = (as_of.year - stamp.year) * 12 + as_of.month - stamp.month
    return raw[:10] if stamp <= as_of and 0 <= age <= _MAX_AGE_MONTHS else None


def _price_and_area(row: dict, *, contract_product: bool = False) -> tuple[float | None, str | None, float | None]:
    basis = str(row.get("areaBasis") or row.get("priceAreaBasis") or "").strip().lower()
    if not basis and contract_product and (row.get("contractAreaSqm") or row.get("contractAreaPy")):
        # The project's product-mix contract defines pricePerPy in contract py.
        basis = "contract"
    price = _positive(
        row.get("pricePerPy") or row.get("price_per_py") or row.get("proposedPricePerPy")
        or row.get("presalePricePerPy") or row.get("rawPricePerPy")
    )
    prefix = _AREA_FIELDS.get(basis)
    if not prefix:
        return price, None, None
    area = _positive(row.get(prefix + "Sqm") or row.get("areaSqm"))
    py = _positive(row.get(prefix + "Py") or row.get("areaPy"))
    if area and py and abs(sqm_to_py(area) - py) > max(0.05, py * 0.01):
        return price, basis, None
    if not area and py:
        area = py_to_sqm(py)
    area = area if area is not None and area >= 0.01 else None
    if not price and area:
        total = _positive(row.get("totalPrice") or row.get("avgUnitPrice"))
        price = _positive(total / sqm_to_py(area)) if total else None
    return price if price is not None and price >= 1 else None, basis, area


def _archive(row: dict) -> str:
    source = _mapping(row.get("sourceDocument"))
    return str(source.get("archiveId") or row.get("archiveId") or row.get("originalFileHash") or "").strip()


def _archive_locator(row: dict, archives: dict[str, dict]) -> dict | None:
    archive_id = _archive(row)
    if archive_id not in archives:
        return None
    locator = _mapping(row.get("sourceLocator") or row.get("source_locator"))
    page = locator.get("pageNumber") or locator.get("page")
    sheet = locator.get("sheetName")
    cell = locator.get("cellReference")
    if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
        return {"archiveId": archive_id, "pageNumber": page, "row": locator.get("row")}
    if isinstance(sheet, str) and sheet and isinstance(cell, str) and cell:
        return {"archiveId": archive_id, "sheetName": sheet, "cellReference": cell}
    return None


def _source_name(row: dict) -> str:
    return str(row.get("sourceName") or row.get("source") or "").strip()[:180]


def _case_group(row: dict) -> str | None:
    category = row.get("comparableCategory")
    if category == "transaction" and row.get("dealKind") == "trade":
        return "transactions"
    if category == "presale":
        return {"presale_contract": "presales", "official_presale_offer": "presaleOffers"}.get(str(row.get("priceType")))
    return None


def _price_terms(row: dict) -> dict:
    """None denotes an undisclosed price term, distinct from an explicit exclusion."""
    vat = row.get("priceIncludesVat")
    items = row.get("includedItems")
    return {
        "priceIncludesVat": vat if isinstance(vat, bool) else None,
        "includedItems": sorted({item.strip().casefold() for item in items if isinstance(item, str) and item.strip()})
        if isinstance(items, list) else None,
    }


def _cases(records: Iterable[dict], archives: dict[str, dict], as_of: date) -> list[dict]:
    latest = {}
    for record in records:
        if record.get("evidenceType") != "sale_comparable" or record.get("reviewStatus") not in {"approved", "rejected", "needs_revision"}:
            continue
        # Records arrive through the scoped market-evidence repository. A
        # validationStatus supplied in the editable project payload has no authority.
        if not record.get("reviewedAt") or not record.get("reviewedBy"):
            continue
        row = {**_mapping(record.get("extractedFields")), **record}
        group = _case_group(row)
        if (not group or row.get("factOrigin") == "auto_supplement" or row.get("sourceAuthority") == "benchmark_proxy"
                or row.get("cancelled") or row.get("cdealDay")):
            continue
        locator = _archive_locator(row, archives)
        stamp = _month_window(row.get("baseDate"), as_of)
        product_type = _product_type(row)
        price, basis, area = _price_and_area(row)
        raw_distance = row.get("distanceM")
        distance = 0.0 if type(raw_distance) in (int, float) and raw_distance == 0 else _positive(raw_distance)
        name = str(row.get("name") or row.get("address") or "").strip()
        if not (locator and stamp and product_type and price and basis and area and distance is not None and name):
            continue
        # Across runs or repeated document copies, keep one case per reported
        # comparison identity and only its most recent human decision.
        terms = _price_terms(row)
        includes = terms["includedItems"]
        identity = (group, product_type, basis, area, stamp, price, str(row.get("address") or name).strip(),
                    terms["priceIncludesVat"], tuple(includes) if includes is not None else None)
        current = latest.get(identity)
        if current and current["reviewedAt"] >= record["reviewedAt"]:
            continue
        latest[identity] = {
            "group": group, "name": name[:180], "productType": product_type,
            "pricePerPy": price, "areaBasis": basis, "areaSqm": area, "distanceM": distance, "baseDate": stamp,
            "sourceName": _source_name(row) or archives[locator["archiveId"]].get("originalFileName"),
            "sourceLocator": locator, "reviewRecordKey": record.get("recordKey"), "priceTerms": terms,
            "reviewedAt": record["reviewedAt"], "reviewStatus": record["reviewStatus"],
        }
    return [case for case in latest.values() if case["reviewStatus"] == "approved"]

def _proposal_rows(project: dict, archives: dict[str, dict]) -> list[tuple[dict, bool]]:
    sales = _mapping(project.get("sales_assumptions") or project.get("salesAssumptions"))
    products = _items(project.get("product_mix") or project.get("productMix") or sales.get("product_mix") or sales.get("productMix"))
    rows = [(row, True) for row in products]
    manual_proposals = _mapping(_mapping(project.get("market")).get("priceBenchmarkProposals"))
    rows.extend((row, False) for row in manual_proposals.values()
                if isinstance(row, dict) and _archive_locator(row, archives))
    for key in ("document_market_evidence", "documentMarketEvidence", "documentParsedMarketFacts",
                "market_evidence", "marketEvidence", "market"):
        section = _mapping(project.get(key))
        meta = {field: section[field] for field in ("dataProvider", "sourceDocument", "baseDate") if field in section}
        rows.extend(({**meta, **row}, True) for row in _items(section.get("productMix") or section.get("product_mix")))
        if section.get("proposedPricePerPy") or section.get("proposed_price_per_py"):
            rows.append(({**section, "proposedPricePerPy": section.get("proposedPricePerPy")
                          or section.get("proposed_price_per_py")}, False))
    return rows


def _summary(matches: list[dict], price: float | None) -> dict:
    matches = sorted(matches, key=lambda case: (case["distanceM"], case["baseDate"], case["name"]))
    count = len(matches)
    anchor = median(case["pricePerPy"] for case in matches) if count >= _MIN_CASE_COUNT else None
    return {
        "count": count,
        "medianPerPy": round(anchor) if anchor else None,
        "deltaPct": round((price - anchor) / anchor, 4) if price and anchor else None,
        "cases": [{key: value for key, value in case.items() if key not in {"group", "reviewStatus"}} for case in matches[:12]],
    }


def analyze_price_benchmark(
    project: dict, *, reviewed_market_evidence: Iterable[dict] = (), as_of: date | None = None,
) -> dict:
    """Match proposal and evidence on product, period, area basis and nearby location."""
    as_of = as_of or datetime.now(timezone(timedelta(hours=9))).date()
    documents = _items(project.get("source_documents") or project.get("sourceDocuments"))
    archives = {_archive(document): document for document in documents if _archive(document)}
    cases = _cases(reviewed_market_evidence, archives, as_of)
    project_type = _mapping(project.get("project")).get("type")
    subjects = []
    seen = set()
    for row, contract_product in _proposal_rows(project, archives):
        price, basis, area = _price_and_area(row, contract_product=contract_product)
        if price is None:
            continue
        source = archives.get(_archive(row))
        provider = str((source or {}).get("dataProvider") or row.get("dataProvider") or row.get("provider") or "").strip().lower()
        provider = _DOCUMENT_PROVIDERS.get(provider, "unspecified")
        product_type = _product_type(row, project_type)
        name = str(row.get("name") or row.get("type") or row.get("productType") or "").strip()[:140]
        stamp = _month_window(row.get("priceBaseDate") or row.get("baseDate") or row.get("asOfDate"), as_of)
        terms = _price_terms(row)
        included_items = terms["includedItems"]
        identity = (provider, product_type, price, basis, area, stamp, terms["priceIncludesVat"],
                    tuple(included_items) if included_items is not None else None)
        if identity in seen:
            continue
        seen.add(identity)
        radius = MARKET_AREA_DEFAULTS[product_type][0] if product_type else None
        matches: dict[str, list[dict]] = {group: [] for group in _GROUPS}
        missing_basis = [field for field, value in {"productType": product_type, "areaBasis": basis,
                                                   "areaSqm": area, "baseDate": stamp}.items() if not value]
        if not missing_basis:
            for case in cases:
                if (case["productType"] == product_type and case["areaBasis"] == basis and case["distanceM"] <= radius
                        and abs(case["areaSqm"] - area) <= area * _AREA_TOLERANCE_RATIO and case["priceTerms"] == terms):
                    matches[case["group"]].append(case)
        groups = {group: _summary(matches[group], price) for group in _GROUPS}
        status = "proposal_basis_required"
        if not missing_basis:
            status = "available" if any(group["medianPerPy"] is not None for group in groups.values()) else "insufficient_data"
        subjects.append({
            **groups, "provider": provider, "productType": product_type, "productName": name or None,
            "pricePerPy": round(price), "areaBasis": basis, "areaSqm": area, "baseDate": stamp,
            "maxDistanceM": radius, "status": status, "sourceLocator": _archive_locator(row, archives),
            "missingBasis": missing_basis, "priceTerms": terms,
        })

    status = "proposal_basis_required"
    if any(subject["status"] == "available" for subject in subjects):
        status = "available"
    elif any(subject["status"] == "insufficient_data" for subject in subjects):
        status = "insufficient_data"
    return {
        "status": status, "asOfDate": as_of.isoformat(), "subjects": subjects,
        "policy": {"maxAgeMonths": _MAX_AGE_MONTHS, "areaToleranceRatio": _AREA_TOLERANCE_RATIO, "minCaseCount": _MIN_CASE_COUNT},
    }


def estimate_reviewed_apartment_price(
    reviewed_market_evidence: Iterable[dict], archive_options: list[dict], *, as_of: date,
    contract_area_py: float, comparable_kind: str, price_terms: dict,
) -> dict:
    """Summarize reviewed cases for a dated apartment sale assumption."""
    group = {"official_presale_offer": "presaleOffers", "presale_contract": "presales", "trade": "transactions"}[comparable_kind]
    archives = {
        option["archiveId"]: {"originalFileName": option["fileName"]} for option in archive_options
    }
    area = py_to_sqm(contract_area_py)
    radius = MARKET_AREA_DEFAULTS["apartment"][0]
    matches = [
        case for case in _cases(reviewed_market_evidence, archives, as_of)
        if case["group"] == group and case["productType"] == "apartment" and case["areaBasis"] == "contract"
        and case["reviewRecordKey"] and case["distanceM"] <= radius
        and abs(case["areaSqm"] - area) <= area * _AREA_TOLERANCE_RATIO and case["priceTerms"] == price_terms
    ]
    matches.sort(key=lambda case: (case["distanceM"], case["baseDate"], case["name"], case["reviewRecordKey"]))
    selected = matches[:12]
    summary = _summary(selected, None)
    if len(selected) >= _MIN_CASE_COUNT:
        summary["medianPerPy"] = median(case["pricePerPy"] for case in selected)
    return {
        **summary, "eligibleCount": len(matches), "areaBasis": "contract", "maxDistanceM": radius,
        "maxAgeMonths": _MAX_AGE_MONTHS, "areaToleranceRatio": _AREA_TOLERANCE_RATIO, "minCaseCount": _MIN_CASE_COUNT,
    }

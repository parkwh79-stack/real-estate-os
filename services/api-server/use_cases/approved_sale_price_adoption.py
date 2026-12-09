"""Attach reviewer-confirmed sales evidence to one frozen cash-flow baseline."""

from __future__ import annotations

from math import fsum, isclose, isfinite
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from core.calculations import sqm_to_py
from core.cash_flow_periods import require_monthly_financing_period
from core.captured_workbook_sales import PRIVATE_HOUSING_PRODUCTS, private_housing_receipt_rows, reviewed_housing_receipts
from use_cases.cash_flow import CASH_FLOW_REQUEST_TYPE, _external_candidate_request
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.statutory_cost_selection import statutory_cost_calendar_base_month

APPROVED_SALE_PRICE_SELECTION = "approvedSalePriceSelection"
MAX_SAFE_WON = 2**53 - 1
_TEXT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_ARCHIVE_ID = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
_POSITIVE_WON = Annotated[int, Field(gt=0, le=MAX_SAFE_WON)]
_WON = Annotated[int, Field(ge=0, le=MAX_SAFE_WON)]
_COLLECTION_FIELDS = (("contract", "contractKrw"), ("interim", "interimKrw"), ("balance", "balanceKrw"))


class SalePriceSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    archiveId: _ARCHIVE_ID
    location: _TEXT


class SaleCollectionMonth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    monthIndex: int = Field(ge=0, le=600)
    contractKrw: _WON
    interimKrw: _WON
    balanceKrw: _WON


class ApprovedSalePriceProduct(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    productId: _TEXT
    housingType: _TEXT
    unitCount: int = Field(gt=0, le=100_000)
    contractAreaPy: float = Field(gt=0, le=10_000, allow_inf_nan=False)
    approvedUnitPriceKrw: _POSITIVE_WON
    priceEvidence: SalePriceSource
    collectionEvidence: SalePriceSource
    collections: list[SaleCollectionMonth] = Field(min_length=1, max_length=601)

    @model_validator(mode="after")
    def reconcile_approved_collections(self) -> ApprovedSalePriceProduct:
        if len({row.monthIndex for row in self.collections}) != len(self.collections):
            raise ValueError("주택형별 수금 월차는 한 번만 입력하세요.")
        expected = self.unitCount * self.approvedUnitPriceKrw
        if expected > MAX_SAFE_WON:
            raise ValueError("주택형 매출이 원 단위 계산 범위를 초과합니다.")
        if sum(row.contractKrw + row.interimKrw + row.balanceKrw for row in self.collections) != expected:
            raise ValueError("주택형별 월 수금 합계와 승인 단가 × 세대수가 일치해야 합니다.")
        return self


class ApprovedSalePriceAdoption(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    baseCalculationRunId: _TEXT
    expectedFinancialInputHash: _ARCHIVE_ID
    confirmedApprovedEvidence: bool
    products: list[ApprovedSalePriceProduct] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def require_confirmed_distinct_products(self) -> ApprovedSalePriceAdoption:
        if not self.confirmedApprovedEvidence:
            raise ValueError("현재 유효한 공고·승인 원본 및 수금 근거와 확인한 값인지 체크하세요.")
        if len({item.productId for item in self.products}) != len(self.products):
            raise ValueError("같은 주택형 계산 행에 가격을 중복 채택할 수 없습니다.")
        if sum(len(item.collections) for item in self.products) > 1200:
            raise ValueError("한 번에 검토할 수 있는 주택형별 수금 행은 총 1,200개입니다.")
        return self

    def archive_ids(self) -> set[str]:
        return {source.archiveId for item in self.products
                for source in (item.priceEvidence, item.collectionEvidence)}


class ApprovedSalePriceBasisConflict(ValueError):
    pass


def _whole_number(value: object) -> int | None:
    if type(value) not in (int, float) or not 0 <= value <= MAX_SAFE_WON:
        return None
    integer = int(value)
    return integer if integer == value else None


def _keyed_rows(rows: object) -> dict[str, dict]:
    if not isinstance(rows, list) or not rows:
        return {}
    keyed = {}
    for row in rows:
        if not isinstance(row, dict):
            return {}
        product_id = row.get("productId")
        if not isinstance(product_id, str) or not product_id or product_id in keyed:
            return {}
        keyed[product_id] = row
    return keyed


def approved_sale_price_basis(run: dict) -> tuple[dict | None, str | None]:
    """Offer only a dated, ordinary engine run with reconciled product rows."""
    snapshot = run.get("inputSnapshot")
    if not (
        run.get("engineKey") == "cash_flow_engine"
        and run.get("status") == "completed"
        and isinstance(run.get("calculationRunId"), str)
        and isinstance(snapshot, dict)
        and snapshot.get("requestType") == CASH_FLOW_REQUEST_TYPE
        and isinstance(run.get("financialInputHash"), str)
        and snapshot.get("financialInputHash") == run["financialInputHash"]
    ):
        return None, "basis_input_unavailable"
    if any(key in snapshot for key in (APPROVED_SALE_PRICE_SELECTION, "marketSaleAssumption")):
        return None, "basis_input_unavailable"
    if "capturedWorkbookCashFlow" in snapshot:
        return _captured_approved_sale_price_basis(run)
    if "statutoryCostSelection" in snapshot:
        return None, "basis_input_unavailable"
    try:
        require_monthly_financing_period(snapshot)
    except ValueError:
        return None, "calendar_month_unconfirmed"
    base_month = statutory_cost_calendar_base_month(snapshot)
    result = run.get("resultSnapshot")
    monthly = result.get("monthlyCashFlow") if isinstance(result, dict) else None
    if (
        not base_month
        or not isinstance(monthly, list) or not monthly or len(monthly) > 601
        or any(not isinstance(row, dict) or row.get("monthIndex") != index
               for index, row in enumerate(monthly))
    ):
        return None, "calendar_month_unconfirmed"

    program = snapshot.get("programRevenueBasis")
    if not isinstance(program, dict) or program.get("status") != "estimated":
        return None, "housing_breakdown_unconfirmed"
    program_rows = _keyed_rows(program.get("rows"))
    mix = _keyed_rows(snapshot.get("productMix"))
    uses = snapshot.get("sourcesAndUses")
    revenue = uses.get("revenue") if isinstance(uses, dict) else None
    baseline = _whole_number(revenue.get("totalSalesRevenue")) if isinstance(revenue, dict) else None
    if (
        not program_rows or program_rows.keys() != mix.keys()
        or baseline is None or baseline == 0 or baseline != _whole_number(program.get("amountKrw"))
    ):
        return None, "housing_breakdown_unconfirmed"

    products = []
    source_total = 0
    for product_id, row in program_rows.items():
        product = mix[product_id]
        row_revenue = _whole_number(row.get("revenue"))
        if row_revenue is None or row_revenue != _whole_number(product.get("totalSalesRevenue")) or row.get("missing"):
            return None, "housing_breakdown_unconfirmed"
        source_total += row_revenue
        if product.get("type") != "apartment" or row.get("isRental") is not False:
            continue
        units = _whole_number(row.get("units"))
        area_py = row.get("contractAreaPy")
        name = row.get("type")
        if (
            not units or units > 100_000 or units != _whole_number(product.get("units"))
            or type(area_py) not in (int, float) or not 0 < area_py <= 10_000
            or not isinstance(name, str) or not name.strip() or name != product.get("productName")
        ):
            return None, "housing_breakdown_unconfirmed"
        products.append({"productId": product_id, "housingType": name.strip(), "unitCount": units,
                         "contractAreaPy": area_py, "baselineRevenueKrw": row_revenue})
    if not products or len(products) > 30 or source_total != baseline:
        return None, "housing_breakdown_unconfirmed"

    return {
        "calculationRunId": run["calculationRunId"], "financialInputHash": run["financialInputHash"],
        "createdAt": run.get("createdAt"), "baseMonth": base_month,
        "lastMonthIndex": len(monthly) - 1, "products": products,
    }, None


def _captured_approved_sale_price_basis(run: dict) -> tuple[dict | None, str | None]:
    snapshot = run["inputSnapshot"]
    base_month = statutory_cost_calendar_base_month(snapshot)
    result = run.get("resultSnapshot")
    monthly = result.get("monthlyCashFlow") if isinstance(result, dict) else None
    capture = snapshot["capturedWorkbookCashFlow"]
    if (
        not base_month or not isinstance(monthly, list) or len(monthly) != len(capture["rows"])
        or result.get("status") != "completed"
        or result.get("sourceBasis") != "captured_workbook_cash_flow" or result.get("analysisOnly") is not True
        or result.get("reportEligible") is not False
        or any(not isinstance(row, dict) or row.get("monthIndex") != index
               or row.get("period") != capture["rows"][index].get("period") for index, row in enumerate(monthly))
    ):
        return None, "calendar_month_unconfirmed"
    mix = _keyed_rows(snapshot.get("productMix"))
    products = []
    for key in sorted(PRIVATE_HOUSING_PRODUCTS):
        row = mix.get(key, {})
        units = _whole_number(row.get("units"))
        area_sqm = row.get("contractAreaSqm")
        name = row.get("productName")
        revenue = _whole_number(row.get("totalSalesRevenue"))
        if (row.get("type") != "apartment" or not units or units > 100_000 or
                type(area_sqm) not in (int, float) or not isfinite(area_sqm) or not 0 < sqm_to_py(area_sqm) <= 10_000
                or not isinstance(name, str) or not name.strip() or revenue is None):
            return None, "housing_breakdown_unconfirmed"
        products.append({"productId": key, "housingType": name, "unitCount": units,
                         "contractAreaPy": round(sqm_to_py(area_sqm), 8), "baselineRevenueKrw": revenue})
    try:
        private_rows = private_housing_receipt_rows(monthly)
    except (ValueError, KeyError, TypeError, AttributeError):
        return None, "housing_breakdown_unconfirmed"
    return {
        "calculationRunId": run["calculationRunId"], "financialInputHash": run["financialInputHash"],
        "createdAt": run.get("createdAt"), "baseMonth": base_month, "lastMonthIndex": len(monthly) - 1,
        "basisKind": "captured_workbook", "sourceFileHash": capture["originalFileHash"],
        "baselineHousingReceiptsKrw": sum(amount for _, amount in private_rows), "products": products,
    }, None


def _locator(source: SalePriceSource, documents: dict[str, dict]) -> dict:
    archived = documents.get(source.archiveId)
    if not archived or archived.get("archiveId") != source.archiveId:
        raise ValueError("현재 프로젝트에 보관한 승인·공고 및 수금 원본을 확인하세요.")
    return {"archiveId": source.archiveId, "fileName": archived["fileName"], "location": source.location}


def replace_product_collection_schedule(
    product: dict, revenue: int, schedule: list[SaleCollectionMonth], last_month: int,
) -> None:
    rows_by_month = {row.monthIndex: row for row in schedule}
    for key in ("pricePerPy", "monthlyCollectionAmounts", "monthlyCollectionRates", "cumulativeCollectionRates"):
        product.pop(key, None)
    product.update(
        totalSalesRevenue=revenue,
        collectionSteps=[
            {"stage": stage, "monthlyCollectionAmounts": [
                getattr(rows_by_month[month], field) if month in rows_by_month else 0
                for month in range(last_month + 1)
            ]} for stage, field in _COLLECTION_FIELDS
        ],
    )


def _attach_approved_product(
    product: dict, reviewed: ApprovedSalePriceProduct, basis: dict, last_month: int, documents: dict[str, dict],
) -> dict:
    if (
        reviewed.housingType != basis["housingType"] or reviewed.unitCount != basis["unitCount"]
        or reviewed.contractAreaPy != basis["contractAreaPy"]
    ):
        raise ApprovedSalePriceBasisConflict("공고의 주택형·세대수·계약면적이 선택한 기준 계산과 일치하지 않습니다.")
    schedule = sorted(reviewed.collections, key=lambda row: row.monthIndex)
    if schedule[-1].monthIndex > last_month:
        raise ValueError("수금 계획이 기준 계산의 월별 기간을 벗어납니다. 달력과 기간을 먼저 검토하세요.")

    price_locator = _locator(reviewed.priceEvidence, documents)
    collections_locator = _locator(reviewed.collectionEvidence, documents)
    revenue = reviewed.unitCount * reviewed.approvedUnitPriceKrw
    replace_product_collection_schedule(product, revenue, schedule, last_month)
    product.update(approvedUnitPriceKrw=reviewed.approvedUnitPriceKrw, collectionSourceLocator=collections_locator)
    return {**basis, "approvedUnitPriceKrw": reviewed.approvedUnitPriceKrw, "approvedRevenueKrw": revenue,
            "priceSourceLocator": price_locator, "collectionSourceLocator": collections_locator,
            "collections": [row.model_dump() for row in schedule]}


def review_approved_sale_price_cash_flow(
    project: dict, base_run: dict, selection: ApprovedSalePriceAdoption, documents: dict[str, dict],
) -> dict:
    basis, _ = approved_sale_price_basis(base_run)
    if not basis or basis["calculationRunId"] != selection.baseCalculationRunId:
        raise ApprovedSalePriceBasisConflict("달력 월차와 주택형별 수입 근거가 저장된 기준 현금흐름을 선택하세요.")
    source = dict(base_run["inputSnapshot"])
    stored_hash = source.pop("financialInputHash")
    if stored_hash != selection.expectedFinancialInputHash or financial_input_hash(source) != stored_hash:
        raise ApprovedSalePriceBasisConflict("기준 계산 입력이 달라졌습니다. 목록을 갱신하고 다시 선택하세요.")

    products = {row["productId"]: row for row in basis["products"]}
    if products.keys() != {item.productId for item in selection.products}:
        raise ApprovedSalePriceBasisConflict("이 기준 계산의 일반분양 공동주택 주택형을 모두 대조하세요.")
    if basis.get("basisKind") == "captured_workbook":
        return _review_captured_sale_price(project, base_run, source, selection, basis, products, documents)
    request = _external_candidate_request(project, source, allow_program_revenue=True)
    if "programAreaBasis" in source:
        request["programAreaBasis"] = source["programAreaBasis"]
    mix = _keyed_rows(request["productMix"])
    reviewed = [
        _attach_approved_product(mix[item.productId], item, products[item.productId], basis["lastMonthIndex"], documents)
        for item in sorted(selection.products, key=lambda item: item.productId)
    ]
    revenue = request["sourcesAndUses"]["revenue"]
    baseline_total = int(revenue["totalSalesRevenue"])
    change = sum(row["approvedRevenueKrw"] - row["baselineRevenueKrw"] for row in reviewed)
    new_total = baseline_total + change
    if new_total > MAX_SAFE_WON:
        raise ValueError("변경된 전체 분양수입이 원 단위 계산 범위를 초과합니다.")
    revenue["totalSalesRevenue"] = new_total
    request["sourceMetadata"].update(
        sourceType="reviewed_sale_price_analysis", analysisOnly=True, reportEligible=False,
    )
    request[APPROVED_SALE_PRICE_SELECTION] = {
        "schemaVersion": "realytics-approved-sale-price-selection-v1", "analysisOnly": True,
        "evidenceReviewStatus": "reviewer_confirmed",
        "baseCalculationRunId": selection.baseCalculationRunId, "baseFinancialInputHash": stored_hash,
        "baseMonth": basis["baseMonth"], "baselineTotalRevenueKrw": baseline_total,
        "approvedScenarioTotalRevenueKrw": new_total, "changeKrw": change, "products": reviewed,
    }
    request["inputEvidenceIds"] = list(dict.fromkeys([
        *(request.get("inputEvidenceIds") or request.get("evidenceIds") or []),
        *sorted(selection.archive_ids()),
    ]))
    return request


def _review_captured_sale_price(
    project: dict, base_run: dict, source: dict, selection: ApprovedSalePriceAdoption,
    basis: dict, products: dict[str, dict], documents: dict[str, dict],
) -> dict:
    # The archived source holds an aggregate. Only reviewer-confirmed type/stage
    # collections can replace that group. Keep the stored workbook capture intact.
    if basis["sourceFileHash"] in selection.archive_ids():
        raise ValueError("재현한 원본의 공동주택 수금은 합계입니다. 주택형별 승인·수금 원본을 별도로 연결하세요.")
    if len({"".join(item.housingType.casefold().split()) for item in selection.products}) != len(products):
        raise ValueError("공고의 주택형을 각각 구분해 주세요.")
    for field in ("priceEvidence", "collectionEvidence"):
        locators = [(getattr(item, field).archiveId, "".join(getattr(item, field).location.casefold().split()))
                    for item in selection.products]
        if len(set(locators)) != len(products):
            raise ValueError("각 주택형의 분양가와 수금 근거 위치를 구분해 주세요.")

    reviewed = []
    for item in sorted(selection.products, key=lambda row: row.productId):
        row = products[item.productId]
        if item.unitCount != row["unitCount"] or not isclose(item.contractAreaPy, row["contractAreaPy"], rel_tol=0, abs_tol=0.001):
            raise ApprovedSalePriceBasisConflict("공고의 세대수와 계약면적이 연결한 원본 주택형과 일치하지 않습니다.")
        if any(period.monthIndex > basis["lastMonthIndex"] for period in item.collections):
            raise ValueError("수금 계획이 기준 계산의 월별 기간을 벗어났습니다.")
        reviewed.append({
            **row, "sourceHousingType": row["housingType"], "housingType": item.housingType,
            "approvedUnitPriceKrw": item.approvedUnitPriceKrw, "approvedRevenueKrw": item.unitCount * item.approvedUnitPriceKrw,
            "priceSourceLocator": _locator(item.priceEvidence, documents),
            "collectionSourceLocator": _locator(item.collectionEvidence, documents),
            "collections": [month.model_dump() for month in sorted(item.collections, key=lambda period: period.monthIndex)],
        })

    baseline_result = base_run["resultSnapshot"]
    total = _whole_number(baseline_result.get("summary", {}).get("totalRevenue"))
    before = basis["baselineHousingReceiptsKrw"]
    verified = reviewed_housing_receipts(reviewed, basis["lastMonthIndex"] + 1)
    after = sum(sum(row.values()) for row in verified)
    if total is None or not 0 <= before <= total or not 0 < after <= MAX_SAFE_WON or total - before + after > MAX_SAFE_WON:
        raise ApprovedSalePriceBasisConflict("기존 영업수입과 변경 후 수금 합계의 대사가 필요합니다.")

    request = _external_candidate_request(project, source, allow_captured=True)
    for key in ("programAreaBasis", "programRevenueBasis", "statutoryCostSelection"):
        if key in source:
            request[key] = source[key]
    request["sourceMetadata"].update(sourceType="captured_workbook_reviewed_sale_price", analysisOnly=True, reportEligible=False)
    request[APPROVED_SALE_PRICE_SELECTION] = {
        "schemaVersion": "realytics-approved-sale-price-selection-v1", "analysisOnly": True,
        "evidenceReviewStatus": "reviewer_confirmed", "basisKind": "captured_workbook",
        "baseCalculationRunId": selection.baseCalculationRunId, "baseFinancialInputHash": selection.expectedFinancialInputHash,
        "baseMonth": basis["baseMonth"], "products": reviewed,
        "baselineTotalRevenueKrw": total, "approvedScenarioTotalRevenueKrw": total - before + after,
        "changeKrw": after - before,
        "capturedWorkbookOverlay": {
            "sourceFileHash": basis["sourceFileHash"], "baselineHousingReceiptsKrw": before,
            "reviewedHousingReceiptsKrw": after, "financingTreatment": "original_workbook_flows_unchanged",
        },
    }
    request["inputEvidenceIds"] = list(dict.fromkeys([
        *(request.get("inputEvidenceIds") or request.get("evidenceIds") or []),
        basis["sourceFileHash"], *sorted(selection.archive_ids()),
    ]))
    return request


def verify_approved_sale_price_reconciliation(request: dict, result: dict, base_run: dict) -> None:
    """Refuse a saved forecast if another product, rounding, or timing broke the total."""
    expected = request[APPROVED_SALE_PRICE_SELECTION]["approvedScenarioTotalRevenueKrw"]
    verify_sale_revenue_reconciliation(expected, result, base_run)


def verify_sale_revenue_reconciliation(expected: int, result: dict, base_run: dict) -> None:
    rows = result["monthlyCashFlow"]
    actual = fsum(value for row in rows for value in row["cashIn"]["salesCollection"].values())
    if (
        len(rows) != len(base_run["resultSnapshot"]["monthlyCashFlow"])
        or result["summary"]["totalRevenue"] != expected or abs(actual - expected) >= 0.5
    ):
        raise ValueError("월 수금 합계와 새 매출 또는 기준 월별 기간이 다릅니다. 다른 상품의 수금계획도 대사하세요.")

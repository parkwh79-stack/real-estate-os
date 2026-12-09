"""Freeze a reviewed nearby-price assumption in an analysis cash-flow scenario."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from agents.market_price_benchmark import estimate_reviewed_apartment_price
from use_cases.approved_sale_price_adoption import (
    MAX_SAFE_WON,
    SaleCollectionMonth,
    approved_sale_price_basis,
    replace_product_collection_schedule,
)
from use_cases.cash_flow import _external_candidate_request
from use_cases.cash_flow_dependencies import financial_input_hash

MARKET_SALE_ASSUMPTION = "marketSaleAssumption"
_TEXT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
_HASH = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
_DATE = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]
_BPS = Annotated[int, Field(ge=0, le=10_000)]
_STAGES = ("contract", "interim", "balance")


class MarketSaleAssumptionPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    plannedRecruitmentDate: _DATE
    housingType: _TEXT
    unitCount: int = Field(gt=0, le=100_000)
    contractAreaPy: float = Field(gt=0, le=10_000, allow_inf_nan=False)
    comparableKind: Literal["official_presale_offer", "presale_contract", "trade"]
    priceIncludesVat: bool
    includedItems: list[_TEXT] = Field(max_length=25)

    @model_validator(mode="after")
    def validate_calendar_date(self) -> MarketSaleAssumptionPreview:
        date.fromisoformat(self.plannedRecruitmentDate)
        return self


class MarketCollectionMonth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    monthIndex: int = Field(ge=0, le=600)
    contractBps: _BPS
    interimBps: _BPS
    balanceBps: _BPS


class MarketSaleAssumptionCalculation(MarketSaleAssumptionPreview):
    baseCalculationRunId: _TEXT
    expectedFinancialInputHash: _HASH
    productId: _TEXT
    expectedMarketBasisHash: _HASH
    collections: list[MarketCollectionMonth] = Field(min_length=1, max_length=601)

    @model_validator(mode="after")
    def validate_collection_shares(self) -> MarketSaleAssumptionCalculation:
        if len({row.monthIndex for row in self.collections}) != len(self.collections):
            raise ValueError("수금 월차는 한 번만 입력하세요.")
        if sum(row.contractBps + row.interimBps + row.balanceBps for row in self.collections) != 10_000:
            raise ValueError("월별 수금 비율의 합은 100% (10,000 bp)여야 합니다.")
        return self


class MarketSaleBasisConflict(ValueError):
    pass


def preview_market_sale_assumption(
    selection: MarketSaleAssumptionPreview, reviewed_evidence: list[dict], archives: list[dict],
    *, today: date | None = None,
) -> dict:
    planned = date.fromisoformat(selection.plannedRecruitmentDate)
    observed = min(planned, today or datetime.now(timezone(timedelta(hours=9))).date())
    terms = {"priceIncludesVat": selection.priceIncludesVat,
             "includedItems": sorted({item.casefold() for item in selection.includedItems})}
    comparable = estimate_reviewed_apartment_price(
        reviewed_evidence, archives, as_of=observed, contract_area_py=selection.contractAreaPy,
        comparable_kind=selection.comparableKind, price_terms=terms,
    )
    anchor = comparable["medianPerPy"]
    unit_price = None
    gross = None
    if anchor is not None:
        unit_price = int((Decimal(str(anchor)) * Decimal(str(selection.contractAreaPy))).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP,
        ))
        gross = unit_price * selection.unitCount
        if unit_price <= 0 or gross > MAX_SAFE_WON:
            raise ValueError("비교 단가로 산정한 분양수입이 원 단위 계산 범위를 벗어납니다.")
    preview = {
        "status": "comparable_basis_available" if gross is not None else "insufficient_comparables",
        "analysisOnly": True,
        "plannedRecruitmentDate": selection.plannedRecruitmentDate,
        "housingType": selection.housingType,
        "unitCount": selection.unitCount,
        "contractAreaPy": selection.contractAreaPy,
        "marketObservedAsOf": observed.isoformat(),
        "comparableKind": selection.comparableKind,
        **terms,
        "unitPriceKrw": unit_price,
        "grossSaleRevenueKrw": gross,
        "comparableBasis": comparable,
    }
    encoded = json.dumps(preview, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return {**preview, "marketBasisHash": sha256(encoded.encode("utf-8")).hexdigest() if gross is not None else None}


def market_sale_recruitment_block(readiness: dict, planned_date: str) -> tuple[str | None, str | None]:
    evidence = readiness["evidence"]
    if evidence["recruitmentNotice"]["status"] == "confirmed":
        return ("documented_recruitment_schedule_available",
                "확인된 모집공고가 있습니다. 공고와 승인 분양가·수금 자료를 먼저 대조하세요.")
    if readiness["route"] == "ordinary_concurrent" and readiness["useClassification"] not in {
        "mixed_use", "officetel", "non_housing",
    }:
        for key in ("startReportAccepted", "startConfirmed", "siteRightSecured", "guaranteeEffective", "recruitmentApproved"):
            milestone = evidence[key]["value"]
            if milestone is not None and planned_date < milestone:
                return ("planned_recruitment_before_documented_prerequisite",
                        f"가정한 모집일이 확인된 선행 일정({milestone})보다 이릅니다.")
    return None, None


def _collection_amounts(
    collections: list[MarketCollectionMonth], revenue: int, earliest: int, last: int,
) -> list[dict]:
    rows = sorted(collections, key=lambda row: row.monthIndex)
    if rows[-1].monthIndex > last or any(
        row.monthIndex < earliest and (row.contractBps or row.interimBps or row.balanceBps) for row in rows
    ):
        raise ValueError("수금은 가정한 분양 월차부터 기준 계산의 마지막 월차 사이에 배치하세요.")

    # Use exact integer arithmetic and allocate remaining won to the greatest remainders.
    shares = [getattr(row, stage + "Bps") for row in rows for stage in _STAGES]
    quotients = [divmod(revenue * share, 10_000) for share in shares]
    amounts = [amount for amount, _ in quotients]
    rounding_order = sorted(range(len(shares)), key=lambda index: -quotients[index][1])
    for index in rounding_order[: revenue - sum(amounts)]:
        amounts[index] += 1
    return [
        {**row.model_dump(), **{
            stage + "Krw": amounts[index * len(_STAGES) + position]
            for position, stage in enumerate(_STAGES)
        }}
        for index, row in enumerate(rows)
    ]


def prepare_market_sale_assumption(
    project: dict, baseline: dict, selection: MarketSaleAssumptionCalculation,
    preview: dict, recruitment_readiness: dict,
) -> dict:
    basis, _ = approved_sale_price_basis(baseline)
    if not basis or basis.get("basisKind") == "captured_workbook" or basis["calculationRunId"] != selection.baseCalculationRunId:
        raise MarketSaleBasisConflict("달력 월차와 주택형별 수입 근거가 저장된 기준 현금흐름을 선택하세요.")
    source = dict(baseline["inputSnapshot"])
    stored_hash = source.pop("financialInputHash")
    if stored_hash != selection.expectedFinancialInputHash or financial_input_hash(source) != stored_hash:
        raise MarketSaleBasisConflict("기준 계산 입력이 달라졌습니다. 목록을 갱신하고 다시 선택하세요.")
    if not preview["marketBasisHash"] or preview["marketBasisHash"] != selection.expectedMarketBasisHash:
        raise MarketSaleBasisConflict("비교 근거가 달라졌습니다. 시장 분양가를 다시 미리보세요.")
    _, block_message = market_sale_recruitment_block(recruitment_readiness, selection.plannedRecruitmentDate)
    if block_message:
        raise MarketSaleBasisConflict(block_message)
    product_basis = next((row for row in basis["products"] if row["productId"] == selection.productId), None)
    if not product_basis or any(
        product_basis[field] != getattr(selection, field) for field in ("housingType", "unitCount", "contractAreaPy")
    ):
        raise MarketSaleBasisConflict("주택형·세대수·계약면적이 기준 계산과 일치하는 상품을 선택하세요.")

    base_month = date.fromisoformat(basis["baseMonth"] + "-01")
    planned = date.fromisoformat(selection.plannedRecruitmentDate)
    month = (planned.year - base_month.year) * 12 + planned.month - base_month.month
    last_month = basis["lastMonthIndex"]
    if not 0 <= month <= last_month:
        raise ValueError("가정한 분양일이 기준 계산의 월별 기간을 벗어납니다.")
    revenue = preview["grossSaleRevenueKrw"]
    schedule = _collection_amounts(selection.collections, revenue, month, last_month)

    request = _external_candidate_request(project, source, allow_program_revenue=True)
    if "programAreaBasis" in source:
        request["programAreaBasis"] = source["programAreaBasis"]
    product = next(row for row in request["productMix"] if row["productId"] == selection.productId)
    product.pop("approvedUnitPriceKrw", None)
    product.pop("collectionSourceLocator", None)
    replace_product_collection_schedule(
        product, revenue, [
            SaleCollectionMonth(monthIndex=row["monthIndex"], contractKrw=row["contractKrw"],
                                interimKrw=row["interimKrw"], balanceKrw=row["balanceKrw"])
            for row in schedule
        ], last_month,
    )
    revenue_inputs = request["sourcesAndUses"]["revenue"]
    original_total = int(revenue_inputs["totalSalesRevenue"])
    change = revenue - product_basis["baselineRevenueKrw"]
    new_total = original_total + change
    if not 0 < new_total <= MAX_SAFE_WON:
        raise ValueError("변경된 전체 분양수입이 원 단위 계산 범위를 벗어납니다.")
    revenue_inputs["totalSalesRevenue"] = new_total
    request["sourceMetadata"].update(
        sourceType="market_sale_assumption", analysisOnly=True, reportEligible=False,
    )
    request[MARKET_SALE_ASSUMPTION] = {
        **preview, "schemaVersion": "realytics-market-sale-assumption-v1",
        "baseCalculationRunId": selection.baseCalculationRunId, "baseFinancialInputHash": stored_hash,
        "baseMonth": basis["baseMonth"], "plannedRecruitmentMonthIndex": month,
        "baselineTotalRevenueKrw": original_total, "scenarioTotalRevenueKrw": new_total,
        "changeKrw": change, "productId": selection.productId, "collections": schedule,
        "recruitmentReadiness": recruitment_readiness,
    }
    archives = {case["sourceLocator"]["archiveId"] for case in preview["comparableBasis"]["cases"]}
    request["inputEvidenceIds"] = list(dict.fromkeys([
        *(request.get("inputEvidenceIds") or request.get("evidenceIds") or []), *sorted(archives),
    ]))
    return request

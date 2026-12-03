"""Read-only sale-price review from project documents and dated legal sources."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from core.housing_sale_price import sum_sale_price_components_krw
from use_cases.housing_sale_price_public_reference import BASIC_BUILDING_COST_NOTICE_TITLE


# KRW counts and totals cross a JSON boundary to the browser.
MAX_EXACT_BROWSER_INTEGER = 2**53 - 1
PositiveInteger = Annotated[int, Field(gt=0, le=MAX_EXACT_BROWSER_INTEGER)]
NonnegativeInteger = Annotated[int, Field(ge=0, le=MAX_EXACT_BROWSER_INTEGER)]
ReviewText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ArchiveId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
IsoDate = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
REQUIRED_PROJECT_EVIDENCE = (
    "대상 사업·주택형의 적용 여부와 기준 사건일을 확인할 자료",
    "해당 주택형의 세대당 분양가격과 포함 항목이 명시된 승인·공고 문서",
)


_PRICE_RULE_TITLE = "공동주택 분양가격의 산정 등에 관한 규칙"
# Article 7 formula reviewed against the official 2026-07-29 edition.
_PRICE_RULE_FORMULA_EDITION = "288503"
_REQUIRED_COST_LAW_TITLES = ("주택법", "주택법 시행령", _PRICE_RULE_TITLE, BASIC_BUILDING_COST_NOTICE_TITLE)
_COST_COMPONENT_KEYS = (
    "landCost", "aboveGroundBasicConstructionCost", "belowGroundBasicConstructionCost", "constructionAddOns",
)


class HousingSalePriceSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    documentSourceId: ArchiveId
    locator: ReviewText


class HousingSalePriceCostComponent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    amountPerUnitKrw: NonnegativeInteger
    source: HousingSalePriceSource


class HousingSalePriceCostBreakdown(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    basisEvent: Literal["recruitment_approval_application", "public_supplier_recruitment_notice"]
    confirmedSameScope: bool
    landCost: HousingSalePriceCostComponent
    aboveGroundBasicConstructionCost: HousingSalePriceCostComponent
    belowGroundBasicConstructionCost: HousingSalePriceCostComponent
    constructionAddOns: HousingSalePriceCostComponent

    @model_validator(mode="after")
    def validate_cost_scope(self) -> HousingSalePriceCostBreakdown:
        if not self.confirmedSameScope:
            raise ValueError("동일 주택형의 세대당 금액인지와 가산비 중복 여부를 확인하세요.")
        if not self.landCost.amountPerUnitKrw or not self.aboveGroundBasicConstructionCost.amountPerUnitKrw:
            raise ValueError("택지 가산비를 포함한 택지비와 지상층 기본형건축비를 입력하세요.")
        return self

    def components(self) -> tuple[tuple[str, HousingSalePriceCostComponent], ...]:
        return tuple((key, getattr(self, key)) for key in _COST_COMPONENT_KEYS)

    def price_per_unit_krw(self) -> int:
        return sum_sale_price_components_krw(
            self.landCost.amountPerUnitKrw,
            self.aboveGroundBasicConstructionCost.amountPerUnitKrw,
            self.belowGroundBasicConstructionCost.amountPerUnitKrw,
            self.constructionAddOns.amountPerUnitKrw,
        )


class HousingSalePriceReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    housingType: ReviewText
    unitCount: PositiveInteger
    proposedPricePerUnitKrw: PositiveInteger | None = None
    documentedUpperPricePerUnitKrw: PositiveInteger | None = None
    source: HousingSalePriceSource | None = None
    researchAsOfDate: IsoDate | None = None
    costBreakdown: HousingSalePriceCostBreakdown | None = None

    @field_validator("researchAsOfDate")
    @classmethod
    def validate_research_date(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("법령 조회 기준일을 연-월-일로 입력하세요.") from exc
        return value

    @model_validator(mode="after")
    def validate_comparison_basis(self) -> HousingSalePriceReviewRequest:
        if (self.documentedUpperPricePerUnitKrw is None) != (self.source is None):
            raise ValueError("문서 기재 상한가와 보관 원본의 근거 위치를 함께 입력하세요.")
        if self.proposedPricePerUnitKrw is None and (
            self.costBreakdown is None or self.documentedUpperPricePerUnitKrw is not None
        ):
            raise ValueError("문서 기재 가격을 비교하려면 세대당 제안가를 입력하세요.")
        if self.costBreakdown and not self.researchAsOfDate:
            raise ValueError("분양가격 구성액의 기준 사건일을 입력하세요.")
        estimated_price = self.costBreakdown.price_per_unit_krw() if self.costBreakdown else 0
        largest_price = max(self.proposedPricePerUnitKrw or 0, self.documentedUpperPricePerUnitKrw or 0, estimated_price)
        if largest_price * self.unitCount > MAX_EXACT_BROWSER_INTEGER:
            raise ValueError("세대수와 세대당 가격을 확인하세요. 합계가 원 단위 비교 범위를 초과합니다.")
        return self


def _verified_cost_law_references(law_research: dict | None, basis_date: str) -> dict[str, dict]:
    if not law_research or law_research.get("asOfDate") != basis_date:
        return {}

    status = law_research.get("lookupStatus", {})
    verified = {}
    for title in _REQUIRED_COST_LAW_TITLES:
        if status.get(title) == "published_edition":
            references = law_research.get("publicReferences", [])
        elif status.get(title) == "reference_found":
            references = law_research.get("references", [])
        else:
            continue
        matched = [
            row for row in references
            if row.get("title") == title
            and row.get("requestedAsOfDate") == basis_date
            and row.get("officialVersionId")
            and row.get("url", "").startswith("https://www.law.go.kr/")
        ]
        if matched and len({row["officialVersionId"] for row in matched}) == 1:
            verified[title] = matched[0]
    return verified


def _build_cost_estimate(
    selection: HousingSalePriceReviewRequest, bound_cost_sources: dict[str, dict],
    law_research: dict | None,
) -> dict | None:
    breakdown = selection.costBreakdown
    if breakdown is None or selection.researchAsOfDate is None:
        return None

    components = []
    for key, component in breakdown.components():
        bound = bound_cost_sources.get(component.source.documentSourceId)
        if not bound or bound.get("archiveId") != component.source.documentSourceId:
            raise ValueError("현재 프로젝트에 보관된 원본을 확인하세요.")
        components.append({
            "key": key,
            "amountPerUnitKrw": component.amountPerUnitKrw,
            "source": {**component.source.model_dump(), "filename": bound["fileName"]},
        })

    verified = _verified_cost_law_references(law_research, selection.researchAsOfDate)
    missing = [title for title in _REQUIRED_COST_LAW_TITLES if title not in verified]
    rule = verified.get(_PRICE_RULE_TITLE)
    rule_edition = rule["officialVersionId"] if rule else None
    supports_formula = rule_edition == _PRICE_RULE_FORMULA_EDITION
    provisional_reason = None
    if rule and not supports_formula:
        provisional_reason = "formula_edition_unsupported"
    elif missing:
        provisional_reason = "law_editions_unverified"
    price = breakdown.price_per_unit_krw()
    proposal = selection.proposedPricePerUnitKrw
    difference = proposal - price if proposal is not None else None
    return {
        "status": "provisional" if provisional_reason else "calculated",
        "provisionalReason": provisional_reason,
        "ruleEditionId": rule_edition,
        "analysisOnly": True,
        "amountVerification": "user_entered",
        "basisEvent": breakdown.basisEvent,
        "basisDate": selection.researchAsOfDate,
        "estimatedPricePerUnitKrw": price,
        "estimatedRevenueKrw": price * selection.unitCount,
        "differencePerUnitKrw": difference,
        "differenceTotalKrw": difference * selection.unitCount if difference is not None else None,
        "missingLawTitles": missing,
        "formulaReference": {
            "title": _PRICE_RULE_TITLE, "article": "제7조",
            "officialVersionId": rule["officialVersionId"], "url": rule["url"],
        } if rule and supports_formula else None,
        "components": components,
    }


def build_housing_sale_price_review(
    selection: HousingSalePriceReviewRequest, bound_source: dict | None, *,
    bound_cost_sources: dict[str, dict] | None = None, law_research: dict | None = None,
) -> dict[str, Any]:
    upper_price = selection.documentedUpperPricePerUnitKrw
    difference = None
    source = None
    status = "documents_required"
    reason = "같은 주택형의 세대당 가격이 명시된 문서를 확인한 뒤 비교할 수 있습니다."
    proposal = selection.proposedPricePerUnitKrw
    if selection.source and upper_price is not None and proposal is not None:
        if not bound_source or bound_source.get("archiveId") != selection.source.documentSourceId:
            raise ValueError("현재 프로젝트에 보관된 원본을 확인하세요.")
        source = {
            "documentSourceId": selection.source.documentSourceId,
            "locator": selection.source.locator,
            "filename": bound_source["fileName"],
        }
        difference = proposal - upper_price
        if difference > 0:
            status = "exceeds_entered_limit"
            reason = "제안가가 사용자가 입력한 문서 기재 상한가를 초과합니다."
        else:
            status = "within_entered_limit"
            reason = "제안가가 사용자가 입력한 문서 기재 상한가 이하입니다."

    return {
        "status": status,
        "applicabilityStatus": "unverified",
        "amountVerification": "user_entered" if source else "missing",
        "costEstimate": _build_cost_estimate(selection, bound_cost_sources or {}, law_research),
        "housingType": selection.housingType,
        "pricingUnit": "KRW_PER_HOUSING_UNIT",
        "unitCount": selection.unitCount,
        "proposedPricePerUnitKrw": selection.proposedPricePerUnitKrw,
        "proposedRevenueKrw": proposal * selection.unitCount if proposal is not None else None,
        "documentedUpperPricePerUnitKrw": upper_price,
        "documentedUpperRevenueKrw": upper_price * selection.unitCount if upper_price is not None else None,
        "differencePerUnitKrw": difference,
        "differenceTotalKrw": difference * selection.unitCount if difference is not None else None,
        "source": source,
        "reason": reason,
        "requiredDocuments": [REQUIRED_PROJECT_EVIDENCE[0]] if source else list(REQUIRED_PROJECT_EVIDENCE),
    }

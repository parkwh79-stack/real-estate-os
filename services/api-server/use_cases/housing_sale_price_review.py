"""Read-only comparison of a proposal with a price recorded in a project document."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


# KRW counts and totals cross a JSON boundary to the browser.
MAX_EXACT_BROWSER_INTEGER = 2**53 - 1
PositiveInteger = Annotated[int, Field(gt=0, le=MAX_EXACT_BROWSER_INTEGER)]
ReviewText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ArchiveId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
IsoDate = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
REQUIRED_PROJECT_EVIDENCE = (
    "대상 사업·주택형의 적용 여부와 기준 사건일을 확인할 자료",
    "해당 주택형의 세대당 분양가격과 포함 항목이 명시된 승인·공고 문서",
)


class HousingSalePriceSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    documentSourceId: ArchiveId
    locator: ReviewText


class HousingSalePriceReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    housingType: ReviewText
    unitCount: PositiveInteger
    proposedPricePerUnitKrw: PositiveInteger
    documentedUpperPricePerUnitKrw: PositiveInteger | None = None
    source: HousingSalePriceSource | None = None
    researchAsOfDate: IsoDate | None = None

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
        largest_price = max(self.proposedPricePerUnitKrw, self.documentedUpperPricePerUnitKrw or 0)
        if largest_price * self.unitCount > MAX_EXACT_BROWSER_INTEGER:
            raise ValueError("세대수와 세대당 가격을 확인하세요. 합계가 원 단위 비교 범위를 초과합니다.")
        return self


def build_housing_sale_price_review(
    selection: HousingSalePriceReviewRequest, bound_source: dict | None,
) -> dict[str, Any]:
    upper_price = selection.documentedUpperPricePerUnitKrw
    difference = None
    source = None
    status = "documents_required"
    reason = "같은 주택형의 세대당 가격이 명시된 문서를 확인한 뒤 비교할 수 있습니다."
    if selection.source and upper_price is not None:
        if not bound_source or bound_source.get("archiveId") != selection.source.documentSourceId:
            raise ValueError("현재 프로젝트에 보관된 원본을 확인하세요.")
        source = {
            "documentSourceId": selection.source.documentSourceId,
            "locator": selection.source.locator,
            "filename": bound_source["fileName"],
        }
        difference = selection.proposedPricePerUnitKrw - upper_price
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
        "housingType": selection.housingType,
        "pricingUnit": "KRW_PER_HOUSING_UNIT",
        "unitCount": selection.unitCount,
        "proposedPricePerUnitKrw": selection.proposedPricePerUnitKrw,
        "proposedRevenueKrw": selection.proposedPricePerUnitKrw * selection.unitCount,
        "documentedUpperPricePerUnitKrw": upper_price,
        "documentedUpperRevenueKrw": upper_price * selection.unitCount if upper_price is not None else None,
        "differencePerUnitKrw": difference,
        "differenceTotalKrw": difference * selection.unitCount if difference is not None else None,
        "source": source,
        "reason": reason,
        "requiredDocuments": [REQUIRED_PROJECT_EVIDENCE[0]] if source else list(REQUIRED_PROJECT_EVIDENCE),
    }

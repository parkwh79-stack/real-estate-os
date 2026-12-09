from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


class ReportCashFlowBasis(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    calculationRunId: str = Field(min_length=1, max_length=256)
    inputHash: str = Field(pattern=r"^[a-f0-9]{64}$")
    resultHash: str = Field(pattern=r"^[a-f0-9]{64}$")


ReportCalculationSlot = Literal[
    "feasibility", "pf", "returns", "waterfall", "unsold_ltv", "tranche_recovery", "permit_schedule", "discount_stress", "pf_liquidity_sizing",
]


class ReportCalculationSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    calculationBases: dict[ReportCalculationSlot, ReportCashFlowBasis] = Field(min_length=1, max_length=9)


PHASE_11_TEMPLATE = "phase-11-pf-review"

PHASE_11_SECTION_ORDER = [
    ("cover", "표지"),
    ("financialTerms", "주요 금융조건 요약표"),
    ("claimPreservation", "주요 채권보전방안"),
    ("discountTrigger", "할인분양 Trigger"),
    ("fundingStructure", "자금조달 구조"),
    ("useOfFunds", "자금 사용 용도"),
    ("landSecuring", "사업부지 확보"),
    ("projectSchedule", "사업추진 일정"),
    ("financialStructureDiagram", "금융구조도"),
    ("salesPaymentSchedule", "분양대금 납입 일정"),
    ("salesRevenueDistribution", "분양수입금 배분"),
    ("summaryCashFlow", "요약 현금흐름표"),
    ("borrowerAnalysis", "차주 분석"),
    ("contractorAnalysis", "시공사 분석"),
    ("marketAnalysis", "분양성 분석"),
    ("businessFeasibility", "사업성 분석"),
    ("exitStrategy", "Exit 전략 및 리스크"),
    ("drawdownConditions", "인출 선행/후행조건"),
    ("eodTriggers", "채무불이행 사유(EOD)"),
    ("fundExecutionOrder", "자금집행 순서 및 변제 충당 순위"),
]

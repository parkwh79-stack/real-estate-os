"""Compare explicitly evidenced public-contribution alternatives on one saved budget."""

from __future__ import annotations

from collections import defaultdict
from math import isfinite
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from domains.feasibility.numeric import excel_round_int
from use_cases.cash_flow_comparison import MAX_SAFE_WON
from use_cases.developer_business_plan import PlanCalculationChoice, developer_plan_calculation


class PolicyPayment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    amountKrw: int = Field(gt=0, le=1_000_000_000_000_000)
    periodIndex: int = Field(ge=0, le=600)


class PolicyScenario(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    archiveId: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    location: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    landCessionSqm: float = Field(default=0, ge=0, le=100_000_000, allow_inf_nan=False)
    cashPayment: PolicyPayment | None = None
    facilityCost: PolicyPayment | None = None
    recognizedValueKrw: int | None = Field(default=None, ge=0, le=1_000_000_000_000_000)

    @model_validator(mode="after")
    def require_contribution(self):
        if not (self.landCessionSqm or self.cashPayment or self.facilityCost):
            raise ValueError("대안에 비교할 토지 제공, 시설 공사비 또는 현금 납부를 넣으세요.")
        return self


class PolicyComparisonRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    calculationBasis: PlanCalculationChoice
    additionalCostsConfirmed: bool
    scenarios: list[PolicyScenario] = Field(min_length=1, max_length=6)


def compare_public_policy_scenarios(
    request: PolicyComparisonRequest, run: dict, sources: dict[str, dict],
) -> dict:
    basis = developer_plan_calculation(run)
    if not basis or any(basis[key] != value for key, value in request.calculationBasis.model_dump().items()):
        raise ValueError("같은 사업수지의 저장 입력과 결과를 다시 선택해 주세요.")
    if not request.additionalCostsConfirmed:
        raise ValueError("시설비와 현금 납부가 기준 사업수지에 중복되지 않는지 확인하세요.")

    result = run["resultSnapshot"]
    captured = result.get("sourceBasis") == "captured_workbook_cash_flow"
    balance_key = "cumulativeCashFlowBeforeAllFinancing" if captured else "cumulativeCashFlowBeforePfDraw"
    balances = [row.get(balance_key) for row in result["monthlyCashFlow"]]
    if any(isinstance(value, bool) or not isinstance(value, (int, float))
           or not isfinite(value) or abs(value) > MAX_SAFE_WON for value in balances):
        raise ValueError("저장된 기간별 조달 전 잔액을 확인하지 못했습니다.")
    base_cost = excel_round_int(result["summary"]["totalProjectCost"])
    baseline = [excel_round_int(value) for value in balances]
    baseline_gap = max(0, -min(baseline))
    scenarios = []
    for scenario in request.scenarios:
        costs: dict[int, int] = defaultdict(int)
        for payment in (scenario.facilityCost, scenario.cashPayment):
            if payment is None:
                continue
            if payment.periodIndex >= len(baseline):
                raise ValueError("납부 위치가 저장 계산 기간을 벗어납니다.")
            costs[payment.periodIndex] += payment.amountKrw
        total_cost = base_cost + sum(costs.values())
        cumulative_cost = 0
        adjusted = []
        for period, value in enumerate(baseline):
            cumulative_cost += costs.get(period, 0)
            adjusted.append(value - cumulative_cost)
        peak_gap = max(0, -min(adjusted))
        if max(abs(total_cost), *(abs(value) for value in adjusted)) > MAX_SAFE_WON:
            raise ValueError("원 단위로 비교할 수 있는 사업수지 범위를 초과했습니다.")
        scenarios.append({
            **scenario.model_dump(),
            "sourceLocator": {**sources[scenario.archiveId], "location": scenario.location},
            "additionalCostKrw": sum(costs.values()),
            "totalProjectCostKrw": total_cost,
            "peakFundingGapKrw": peak_gap,
            "fundingGapIncreaseKrw": peak_gap - baseline_gap,
            "endingBeforeFundingKrw": adjusted[-1],
            "appliedPayments": [{"periodIndex": key, "amountKrw": value} for key, value in sorted(costs.items())],
        })
    return {
        "schemaVersion": "realytics-public-policy-scenarios-v1",
        "calculationBasis": basis,
        "baselineTotalCostKrw": base_cost,
        "baselinePeakFundingGapKrw": baseline_gap,
        "analysisOnly": True,
        "reportEligible": False,
        "scenarios": scenarios,
    }

"""Build a funding sensitivity from a verified cash-flow snapshot."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.pf_liquidity_sizing import compare_pf_draw_strategies, size_incremental_pf
from domains.feasibility.numeric import excel_round_int
from use_cases.cash_flow_comparison import content_hash, run_issues
from use_cases.pf_sizing_term_sheet import build_pf_sizing_term_sheet
from use_cases.pf_funding_evidence import build_pf_funding_evidence


ENGINE_KEY = "pf_liquidity_sizing"
ENGINE_VERSION = "pf-liquidity-sizing-v1"
COMPARISON_VERSION = "pf-liquidity-comparison-v1"
MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


class PfSizingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anchorCalculationRunId: str = Field(min_length=1, max_length=200)
    stage: Literal["bridge", "main_pf"]
    basisMode: Literal["supplemental", "replace_planned_pf"]
    minimumCashWon: int = Field(default=0, strict=True, ge=0)
    annualInterestRatePct: str | None = Field(default=None, max_length=32)
    upfrontFeeRatePct: str | None = Field(default=None, max_length=32)
    availableFromMonth: str | None = Field(default=None, pattern=MONTH_PATTERN)
    maturityMonth: str | None = Field(default=None, pattern=MONTH_PATTERN)
    compareDrawStrategies: bool = Field(default=False, strict=True)
    useSourceTerms: bool = Field(default=True, strict=True)
    reservePercentOfEssentialCost: str | None = Field(default=None, max_length=24)
    scheduledPrincipalWon: dict[str, Annotated[int, Field(strict=True, gt=0)]] | None = Field(default=None, max_length=240)


def _calendar_month(base_month: str, index: int) -> str:
    first = date.fromisoformat(f"{base_month}-01")
    year, month0 = divmod(first.year * 12 + first.month - 1 + index, 12)
    return date(year, month0 + 1, 1).isoformat()[:7]


def _source_amount(values: dict, rows: tuple[int, ...]) -> int:
    return sum(excel_round_int(amount) for key, amount in values.items() if key.startswith(tuple(f"row_{number}_" for number in rows)))


def _reserve(request: PfSizingRequest, costs: dict) -> dict:
    rate = request.reservePercentOfEssentialCost
    essential = (costs.get("categoryTotalsWon") or {}).get("essential")
    essential_reserve = None
    if rate is not None:
        try:
            percent = Decimal(rate)
        except InvalidOperation as exc:
            raise ValueError("필수사업비 대비 예비비율을 확인해 주세요.") from exc
        if not percent.is_finite() or not 0 <= percent <= 100:
            raise ValueError("예비비율은 0~100%로 입력해 주세요.")
        if percent and (essential is None or essential <= 0):
            raise ValueError("금액이 분류된 필수사업비가 없습니다. 최소 보유 현금에 예비비를 직접 입력하세요.")
        essential_reserve = int((Decimal(essential or 0) * percent / 100).to_integral_value(rounding=ROUND_CEILING))
    return {"requiredReserveWon": max(request.minimumCashWon, essential_reserve or 0),
            "fixedMinimumCashWon": request.minimumCashWon, "essentialCostWon": essential,
            "percentOfEssentialCost": rate, "essentialCostReserveWon": essential_reserve}


def _term_value(term: dict | None):
    return (term or {}).get("value")


def _effective_terms(request: PfSizingRequest, source: dict) -> dict:
    source_rate = _term_value(source.get("annualInterestRatePct"))
    source_fees = source.get("feeItems") or []
    source_fee = source.get("modeledFeeRatePct")
    if source_fee is None and source_fees and all(fee.get("ratePct") is not None and fee.get("usableForModel") is True for fee in source_fees):
        source_fee = str(sum(Decimal(str(fee["ratePct"])) for fee in source_fees))
    annual = request.annualInterestRatePct
    fee = request.upfrontFeeRatePct
    maturity = request.maturityMonth
    planned_maturity = source.get("lastRepaymentMonth")
    if request.useSourceTerms:
        if annual is None and source_rate is not None:
            annual = str(source_rate)
        if fee is None and source_fee is not None:
            fee = str(source_fee)
        if maturity is None and planned_maturity:
            maturity = str(planned_maturity)
    interest_timing = "closing" if request.useSourceTerms and ((source.get("annualInterestRatePct") or {}).get("interestBasis") == "closing_principal_monthly") else "opening"
    planned_draws = [item["month"] for item in source.get("plannedDrawItems") or [] if item["amountWon"] > 0]
    planned_first = min(planned_draws, default=None)
    replacing_with_source = request.basisMode == "replace_planned_pf" and request.useSourceTerms
    available = request.availableFromMonth or (planned_first if replacing_with_source else None)
    source_schedule = {}
    if replacing_with_source and maturity and maturity == planned_maturity:
        for item in source.get("repaymentItems") or []:
            if item["month"] < maturity:
                source_schedule[item["month"]] = source_schedule.get(item["month"], 0) + item["amountWon"]
    schedule = request.scheduledPrincipalWon if request.scheduledPrincipalWon is not None else source_schedule
    if any(amount <= 0 or date.fromisoformat(month + "-01").isoformat()[:7] != month
           for month, amount in schedule.items()):
        raise ValueError("월별 원금 상환은 YYYY-MM과 양의 원 단위 정수로 입력해 주세요.")
    return {
        "annualInterestRatePct": annual, "upfrontFeeRatePct": fee, "maturityMonth": maturity,
        "availableFromMonth": available, "scheduledPrincipalWon": schedule,
        "availabilityBasis": "사용자 가정" if request.availableFromMonth else
            ("원본 최초 계획 인출월부터 가능하다고 가정" if available else "인출 선행조건·가능월 미확인"),
        "interestTiming": interest_timing,
        "interestBasis": "사용자 가정" if request.annualInterestRatePct is not None else
            ("원본 계획 금리로 분석" if annual is not None else "미확인 · 추가 금리 비용 미반영"),
        "feeBasis": "인출액에 부과하는 분석 가정" if fee is not None else "미확인 · 수수료 미반영",
        "maturityBasis": "사용자 가정" if request.maturityMonth is not None else
            ("원본 마지막 계획 상환월을 모형 만기로 가정" if maturity else "미확인 · 잔여 원금의 만기 일시상환 미반영"),
        "repaymentBasis": ("입력한 월별 정액 원금과 만기 잔액 상환 가정" if request.scheduledPrincipalWon else
            "원본 중도상환액을 유지하고 최종월에 모형 잔여 원금을 상환하는 가정" if source_schedule else
            "모형 만기 일시상환 가정" if maturity else "상환 조건과 만기 미확인"),
    }


def build_sizing_record(anchor: dict, request: PfSizingRequest, *, project_name: str, archived_workbook: bytes | None = None) -> dict:
    if run_issues(anchor) or not anchor.get("financialInputHash"):
        raise ValueError("검산된 저장 현금흐름을 선택해 주세요.")
    result = anchor["resultSnapshot"]
    basis = result.get("periodBasis") or {}
    if basis.get("kind") != "calendar_monthly":
        raise ValueError("실제 달력 기준월과 연결한 월별 현금흐름으로 먼저 저장해 주세요.")
    capture = anchor["inputSnapshot"].get("capturedWorkbookCashFlow") or {}
    captured = result.get("sourceBasis") == "captured_workbook_cash_flow"
    replace = request.basisMode == "replace_planned_pf"
    can_replace = captured and capture.get("sourceProfile") == "sangbong-sale-feasibility"
    stage_rows = (116, 221) if request.stage == "main_pf" else (97, 98, 99, 101, 102, 103, 207, 223)
    if replace and (request.stage != "main_pf" or not can_replace):
        raise ValueError("기존 본PF 재산정은 본PF 인출·상환 행을 확인한 상봉 일반분양 기준에서 사용할 수 있습니다.")
    if not captured and not basis.get("baseMonth"):
        raise ValueError("사업의 달력 기준 시작월을 확인한 계산을 선택해 주세요.")

    evidence = build_pf_funding_evidence(anchor, stage=request.stage, basis_mode=request.basisMode,
                                         archived_workbook=archived_workbook) if request.compareDrawStrategies else {}
    costs = evidence.get("costUses") or {}
    source_terms = deepcopy(evidence.get("sourceTerms") or {})
    reserve = _reserve(request, costs) if request.compareDrawStrategies else None
    terms = _effective_terms(request, source_terms) if request.compareDrawStrategies else {}
    take_out_source_interest = request.compareDrawStrategies and replace and terms.get("annualInterestRatePct") is not None
    take_out_source_fees = request.compareDrawStrategies and replace and terms.get("upfrontFeeRatePct") is not None
    if terms:
        source_terms["modeledTerms"] = terms
        source_terms["missing"] = evidence.get("missing") or []
    monthly = []
    restricted = {}
    source_path = {}
    source_stage_amounts_known = can_replace
    recorded_balances = []
    archived_draw = archived_repayment = running_exclusion = expense_replaced = 0
    source_reserve_by_month = evidence.get("debtReserveClosingByMonth") or {}
    blocked_by_edited_funding = False
    cash_basis = "combined_cash_not_operating_liquidity" if captured else "saved_available_operating_cash"
    for row in result["monthlyCashFlow"]:
        index = row["monthIndex"]
        if captured:
            month = row["period"]
            # Captured loan flows have worksheet row keys. The sale profile
            # identifies the main PF rows independently of other facilities.
            draws, repayments = row["cashIn"]["pfDraw"], row["loanRepayment"]
            if "editable_workbook_assumption" in draws or "editable_workbook_assumption" in repayments:
                source_stage_amounts_known = False
                blocked_by_edited_funding = True
                if replace:
                    raise ValueError("Excel에서 조달·상환 합계를 수정한 실행은 본PF 원본 행을 구분할 수 없습니다. 추가 조달로 검토하거나 원본 재현 계산을 선택하세요.")
            draw = _source_amount(draws, stage_rows) if can_replace else 0
            repayment = _source_amount(repayments, stage_rows) if can_replace else 0
            archived_draw += draw
            archived_repayment += repayment
            if replace:
                running_exclusion += repayment - draw
                recorded_charges = (evidence.get("replaceableFinanceCostsByMonth") or {}).get(month) or {}
                adjustment = ((recorded_charges.get("interestWon", 0) if take_out_source_interest else 0)
                              + (recorded_charges.get("feeWon", 0) if take_out_source_fees else 0))
                running_exclusion += adjustment
                expense_replaced += adjustment
            closing = excel_round_int(row["endingCash"])
        else:
            month = _calendar_month(basis["baseMonth"], index)
            # The reserve account is restricted, even when total cash is positive.
            if not row.get("operatingLiquidity") or not isinstance(row.get("accounts"), dict) or row["accounts"].get("endingOperatingCash") is None:
                raise ValueError("가용 운영현금과 상환 유보금이 구분된 계산을 선택해 주세요.")
            closing = excel_round_int(row["accounts"]["endingOperatingCash"])
        recorded_balances.append(closing)
        monthly.append((month, closing + running_exclusion))
        if month in source_reserve_by_month:
            restricted[month] = max(0, excel_round_int(source_reserve_by_month[month]) + (archived_repayment if replace else 0))
        if captured:
            check = capture["periodChecks"][index]
            source_path[month] = {key: val for key, val in {
                "sheetName": row["sourceLocator"].get("sheetName"),
                "cell": check.get("balanceCell"),
            }.items() if val}

    comparison = None
    if request.compareDrawStrategies:
        if len(restricted) == len(monthly) and not blocked_by_edited_funding:
            monthly = [(month, cash - restricted[month]) for month, cash in monthly]
            cash_basis = "operating_cash_excluding_restricted_reserve"
        else:
            restricted = {}
        comparison = compare_pf_draw_strategies(
            monthly, minimum_cash_won=reserve["requiredReserveWon"],
            available_from_month=terms["availableFromMonth"], maturity_month=terms["maturityMonth"],
            annual_interest_rate_pct=terms["annualInterestRatePct"] or 0,
            upfront_fee_rate_pct=terms["upfrontFeeRatePct"] or 0,
            repayment_schedule_won=terms["scheduledPrincipalWon"],
            interest_timing=terms["interestTiming"],
            restricted_balances=restricted or None,
        )
        source_accounts = {key: value for key, value in (evidence.get("sourceOperatingLiquidity") or {}).items()
                           if key != "debtReserveClosingByMonth"}
        comparison.update(reserve=reserve, cashBasis=cash_basis, sourceFinanceCostsReplacedWon=expense_replaced,
                          sourceOperatingLiquidity=source_accounts or None)
        sizing = comparison["singleDraw"]
        plans = (sizing, comparison["stagedDraw"])
    else:
        sizing = size_incremental_pf(
            monthly, minimum_cash_won=request.minimumCashWon,
            available_from_month=request.availableFromMonth, maturity_month=request.maturityMonth,
            annual_interest_rate_pct=request.annualInterestRatePct if request.annualInterestRatePct is not None else 0,
            upfront_fee_rate_pct=request.upfrontFeeRatePct if request.upfrontFeeRatePct is not None else 0,
        )
        plans = (sizing,)
    for plan in plans:
        for projected, source_row in zip(plan["monthly"], result["monthlyCashFlow"], strict=True):
            projected["monthIndex"] = source_row["monthIndex"]
            cell = source_path.get(projected["month"], {}).get("cell")
            if cell:
                projected["sourceCell"] = cell
    anchor_id = anchor["calculationRunId"]
    version = COMPARISON_VERSION if comparison else ENGINE_VERSION
    excluded = {"anchorCalculationRunId"}
    if not comparison:
        excluded.update({"compareDrawStrategies", "useSourceTerms", "reservePercentOfEssentialCost", "scheduledPrincipalWon"})
    input_snapshot = {
        **request.model_dump(exclude=excluded, mode="json"),
        "parentCalculationRunId": anchor_id,
        "parentFinancialInputHash": anchor["financialInputHash"],
        "parentResultHash": content_hash(result),
    }
    if comparison:
        input_snapshot.update(effectiveFinancingTerms=terms, effectiveReserve=reserve,
                              sourceEvidenceHash=content_hash(evidence))
    digest = content_hash({"engineVersion": version, "input": input_snapshot})
    source = {
        "calculationRunId": anchor_id, "financialInputHash": anchor["financialInputHash"],
        **({"documentName": capture["sourceName"]} if capture.get("sourceName") else {}),
        **source_path.get(sizing["firstShortfallMonth"] or min(monthly, key=lambda p: p[1])[0], {}),
    }
    baseline = {
        "recordedPlanMinCashWon": min(recorded_balances),
        "archivedPfDrawWon": archived_draw if source_stage_amounts_known else None,
        "archivedPrincipalRepaidWon": archived_repayment if source_stage_amounts_known else None,
        "sourceLocator": source,
    }
    sheet_terms = {
        **{key: value for key, value in sizing.items() if key != "monthly"},
        **{key: baseline[key] for key in ("recordedPlanMinCashWon", "archivedPfDrawWon", "archivedPrincipalRepaidWon")},
        "basisMode": request.basisMode,
        "annualInterestRatePct": terms.get("annualInterestRatePct", request.annualInterestRatePct),
        "upfrontFeeRatePct": terms.get("upfrontFeeRatePct", request.upfrontFeeRatePct),
    }
    run_id = f"calc:{ENGINE_KEY}:{digest}"
    term_sheet = build_pf_sizing_term_sheet(
        calculation_run_id=anchor_id, project_name=project_name, stage=request.stage,
        terms=sheet_terms, source_locator=source,
        **({"comparison": comparison, "cost_breakdown": costs, "term_evidence": source_terms} if comparison else {}),
    )
    return {
        "engineKey": ENGINE_KEY, "engineVersion": version, "calculationRunId": run_id,
        **({"inputDigest": {"capturePolicy": "effective_request_v1"}} if comparison else {}),
        "financialInputHash": digest, "inputSnapshot": input_snapshot, "sourceLocator": source,
        "inputEvidenceIds": anchor.get("inputEvidenceIds") or [],
        "assumptionIds": anchor.get("assumptionIds") or [],
        "resultSnapshot": {
            "analysisOnly": True, "reportEligible": False,
            "sizing": sizing, "baseline": baseline, "termSheet": term_sheet,
            **({"comparison": comparison, "costUses": costs, "sourceTerms": source_terms} if comparison else {}),
        },
    }

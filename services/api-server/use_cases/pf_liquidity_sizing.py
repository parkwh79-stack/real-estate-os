"""Build a funding sensitivity from a verified cash-flow snapshot."""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from core.pf_liquidity_sizing import size_incremental_pf
from domains.feasibility.numeric import excel_round_int
from use_cases.cash_flow_comparison import content_hash, run_issues
from use_cases.pf_sizing_term_sheet import build_pf_sizing_term_sheet


ENGINE_KEY = "pf_liquidity_sizing"
ENGINE_VERSION = "pf-liquidity-sizing-v1"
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


def _calendar_month(base_month: str, index: int) -> str:
    first = date.fromisoformat(f"{base_month}-01")
    year, month0 = divmod(first.year * 12 + first.month - 1 + index, 12)
    return date(year, month0 + 1, 1).isoformat()[:7]


def _source_amount(values: dict, rows: tuple[int, ...]) -> int:
    return sum(excel_round_int(amount) for key, amount in values.items() if key.startswith(tuple(f"row_{number}_" for number in rows)))


def build_sizing_record(anchor: dict, request: PfSizingRequest, *, project_name: str) -> dict:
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

    monthly = []
    source_path = {}
    source_stage_amounts_known = can_replace
    recorded_balances = []
    archived_draw = archived_repayment = running_exclusion = 0
    for row in result["monthlyCashFlow"]:
        index = row["monthIndex"]
        if captured:
            month = row["period"]
            # Captured loan flows have worksheet row keys. The sale profile
            # identifies the main PF rows independently of other facilities.
            draws, repayments = row["cashIn"]["pfDraw"], row["loanRepayment"]
            if "editable_workbook_assumption" in draws or "editable_workbook_assumption" in repayments:
                source_stage_amounts_known = False
                if replace:
                    raise ValueError("Excel에서 조달·상환 합계를 수정한 실행은 본PF 원본 행을 구분할 수 없습니다. 추가 조달로 검토하거나 원본 재현 계산을 선택하세요.")
            draw = _source_amount(draws, stage_rows) if can_replace else 0
            repayment = _source_amount(repayments, stage_rows) if can_replace else 0
            archived_draw += draw
            archived_repayment += repayment
            if replace:
                running_exclusion += repayment - draw
            closing = excel_round_int(row["endingCash"])
        else:
            month = _calendar_month(basis["baseMonth"], index)
            # The reserve account is restricted, even when total cash is positive.
            if not row.get("operatingLiquidity") or not isinstance(row.get("accounts"), dict) or row["accounts"].get("endingOperatingCash") is None:
                raise ValueError("가용 운영현금과 상환 유보금이 구분된 계산을 선택해 주세요.")
            closing = excel_round_int(row["accounts"]["endingOperatingCash"])
        recorded_balances.append(closing)
        monthly.append((month, closing + running_exclusion))
        if captured:
            check = capture["periodChecks"][index]
            source_path[month] = {key: val for key, val in {
                "sheetName": row["sourceLocator"].get("sheetName"),
                "cell": check.get("balanceCell"),
            }.items() if val}

    sizing = size_incremental_pf(
        monthly,
        minimum_cash_won=request.minimumCashWon,
        available_from_month=request.availableFromMonth,
        maturity_month=request.maturityMonth,
        annual_interest_rate_pct=request.annualInterestRatePct if request.annualInterestRatePct is not None else 0,
        upfront_fee_rate_pct=request.upfrontFeeRatePct if request.upfrontFeeRatePct is not None else 0,
    )
    for projected, source_row in zip(sizing["monthly"], result["monthlyCashFlow"], strict=True):
        projected["monthIndex"] = source_row["monthIndex"]
        cell = source_path.get(projected["month"], {}).get("cell")
        if cell:
            projected["sourceCell"] = cell
    anchor_id = anchor["calculationRunId"]
    input_snapshot = {
        **request.model_dump(exclude={"anchorCalculationRunId"}, mode="json"),
        "parentCalculationRunId": anchor_id,
        "parentFinancialInputHash": anchor["financialInputHash"],
        "parentResultHash": content_hash(result),
    }
    digest = content_hash({"engineVersion": ENGINE_VERSION, "input": input_snapshot})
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
        "annualInterestRatePct": request.annualInterestRatePct,
        "upfrontFeeRatePct": request.upfrontFeeRatePct,
    }
    run_id = f"calc:{ENGINE_KEY}:{digest}"
    term_sheet = build_pf_sizing_term_sheet(
        calculation_run_id=anchor_id, project_name=project_name, stage=request.stage,
        terms=sheet_terms, source_locator=source,
    )
    return {
        "engineKey": ENGINE_KEY, "engineVersion": ENGINE_VERSION, "calculationRunId": run_id,
        "financialInputHash": digest, "inputSnapshot": input_snapshot, "sourceLocator": source,
        "inputEvidenceIds": anchor.get("inputEvidenceIds") or [],
        "assumptionIds": anchor.get("assumptionIds") or [],
        "resultSnapshot": {
            "analysisOnly": True, "reportEligible": False,
            "sizing": sizing, "baseline": baseline, "termSheet": term_sheet,
        },
    }

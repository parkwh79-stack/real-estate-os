"""Compare permit dates with dated PF financing and an explicit operating cash plan."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from core.dated_financing import MAX_AMOUNT_KRW, MAX_MODEL_DAYS, run_dated_financing
from use_cases.draw_condition_review import DrawConditionReview, prepare_draw_condition_review


PERMIT_SCHEDULE_VERSION = "realytics-permit-schedule-review-v1"
_MAX_SAFE_KRW = (1 << 53) - 1
_MAX_MOVEMENTS = 200
_MAX_DRAWS = 50
_MAX_ARCHIVES = 32
_MOVEMENT_COLUMNS = {
    "receipt": "receipts",
    "construction_payment": "constructionPayments",
    "other_payment": "otherPayments",
}
_DrawKey = tuple[str, str]


def _calendar_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError("유효한 연-월-일 날짜를 입력하세요.") from exc


_IsoDate = Annotated[
    str,
    StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"),
    AfterValidator(_calendar_date),
]


class _ArchiveSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    archiveId: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    location: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class _OperatingMovement(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    movementId: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    date: _IsoDate
    kind: Literal["receipt", "construction_payment", "other_payment"]
    amount: Annotated[int, Field(gt=0, le=MAX_AMOUNT_KRW)]
    shiftWithPermit: bool
    source: _ArchiveSource | None = None

    @model_validator(mode="after")
    def validate_shift(self) -> _OperatingMovement:
        if self.shiftWithPermit and self.kind != "construction_payment":
            raise ValueError("인허가에 따라 이동할 운영계정 항목은 공사비 지급으로 지정하세요.")
        return self


class _OperatingDraw(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    trancheId: Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"\S")]
    drawDate: _IsoDate
    shiftWithPermit: bool

    def key(self) -> _DrawKey:
        return self.trancheId, self.drawDate


class PermitScheduleReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    baselinePermitDate: _IsoDate
    revisedPermitDate: _IsoDate
    permitSource: _ArchiveSource | None = None
    openingOperatingCash: Annotated[int, Field(ge=0, le=MAX_AMOUNT_KRW)]
    operatingCashMovements: list[_OperatingMovement] = Field(max_length=_MAX_MOVEMENTS)
    operatingDraws: list[_OperatingDraw] = Field(max_length=_MAX_DRAWS)

    @model_validator(mode="after")
    def validate_plan(self) -> PermitScheduleReview:
        delay = _permit_delay(self)
        if not 0 < delay.days <= MAX_MODEL_DAYS:
            raise ValueError("변경 인허가일은 기준일보다 늦고 50년 이내여야 합니다.")
        if len({row.movementId for row in self.operatingCashMovements}) != len(self.operatingCashMovements):
            raise ValueError("같은 운영계정 항목 식별자를 중복으로 입력할 수 없습니다.")
        if len({row.key() for row in self.operatingDraws}) != len(self.operatingDraws):
            raise ValueError("운영계정으로 들어오는 같은 대출·인출일을 중복 지정할 수 없습니다.")
        if len(permit_schedule_archive_ids(self)) > _MAX_ARCHIVES:
            raise ValueError(f"한 계산에서 인허가 및 운영계정 원본을 {_MAX_ARCHIVES}개까지 연결할 수 있습니다.")
        return self


def permit_schedule_archive_ids(selection: PermitScheduleReview) -> set[str]:
    archives = {row.source.archiveId for row in selection.operatingCashMovements if row.source is not None}
    if selection.permitSource is not None:
        archives.add(selection.permitSource.archiveId)
    return archives


def _permit_delay(selection: PermitScheduleReview) -> timedelta:
    return date.fromisoformat(selection.revisedPermitDate) - date.fromisoformat(selection.baselinePermitDate)


def _shifted_date(value: str, delay: timedelta) -> str:
    try:
        return (date.fromisoformat(value) + delay).isoformat()
    except OverflowError as exc:
        raise ValueError("지연을 적용한 날짜가 입력 가능한 범위를 벗어났습니다.") from exc


def _resolve_source(source: _ArchiveSource, sources: dict[str, dict]) -> dict:
    resolved = sources.get(source.archiveId)
    if (not isinstance(resolved, dict) or resolved.get("archiveId") != source.archiveId
            or not isinstance(resolved.get("fileName"), str) or not resolved["fileName"].strip()):
        raise ValueError("현재 프로젝트의 보관 원본과 문서 위치를 확인하세요.")
    return {**source.model_dump(), "fileName": resolved["fileName"]}


def _revised_financing(
    assumptions: dict, selected: list[_OperatingDraw], delay: timedelta,
) -> tuple[dict, dict[_DrawKey, str], list[dict]]:
    """Change explicitly selected dates after the baseline has passed engine validation."""
    revised = deepcopy(assumptions)
    requested = {
        (tranche["trancheId"], draw["date"]): draw
        for tranche in revised["tranches"] for draw in tranche["draws"]
    }
    shifted_dates = {}
    moved = []
    for row in selected:
        draw = requested.get(row.key())
        if draw is None:
            raise ValueError("선택한 운영계정 인출의 대출과 날짜가 금융 계획에 있는지 확인하세요.")
        if row.shiftWithPermit:
            revised_date = _shifted_date(row.drawDate, delay)
            draw["date"] = revised_date
            shifted_dates[row.key()] = revised_date
            moved.append({"trancheId": row.trancheId, "requested": draw["amount"],
                          "baselineDate": row.drawDate, "revisedDate": revised_date})

    for tranche in revised["tranches"]:
        if len({draw["date"] for draw in tranche["draws"]}) != len(tranche["draws"]):
            raise ValueError(f'{tranche["trancheId"]} 대출의 변경 인출일이 기존 인출일과 겹칩니다.')
    return revised, shifted_dates, moved


def _revised_draw_conditions(
    selection: DrawConditionReview, shifted_dates: dict[_DrawKey, str],
) -> DrawConditionReview:
    # A binding follows its draw. The date recorded on each piece of evidence is fixed.
    return DrawConditionReview.model_validate({
        "bindings": [
            {**binding.model_dump(), "drawDate": shifted_dates.get(binding.key(), binding.drawDate)}
            for binding in selection.bindings
        ],
    })


def _daily_totals() -> dict[str, int]:
    return {"receipts": 0, "operatingDrawn": 0, "constructionPayments": 0, "otherPayments": 0}


def _operating_case(
    opening_cash: int,
    movements: list[tuple[_OperatingMovement, str]],
    draw_keys: set[_DrawKey],
    result: dict,
    draw_review: dict | None,
) -> dict:
    as_of = result["asOfDate"]
    day_totals = defaultdict(_daily_totals)
    for movement, effective_date in movements:
        if effective_date <= as_of:
            day_totals[effective_date][_MOVEMENT_COLUMNS[movement.kind]] += movement.amount
    conditions_by_key = {
        (binding["trancheId"], binding["drawDate"]): binding
        for binding in (draw_review or {}).get("bindings", [])
    }
    operating_draws = []
    for draw in result["draws"]:
        key = draw["trancheId"], draw["date"]
        if key not in draw_keys:
            continue
        day_totals[draw["date"]]["operatingDrawn"] += draw["drawn"]
        binding = conditions_by_key.get(key)
        if binding is None:
            operating_draws.append(draw)
            continue
        condition = {
            "status": binding["status"],
            "otherConditionsMet": binding["otherConditionsMet"],
            "conditions": [
                {"label": item["label"], "status": item["status"]}
                for item in binding["conditions"]
            ],
        }
        operating_draws.append({**draw, "conditionReview": condition})

    ledger = []
    first_shortfall = None
    peak_shortfall = 0
    total_operating_drawn = 0
    balance = opening_cash
    for day, totals in sorted(day_totals.items()):
        opening = balance
        total_operating_drawn += totals["operatingDrawn"]
        balance += totals["receipts"] + totals["operatingDrawn"]
        balance -= totals["constructionPayments"] + totals["otherPayments"]
        if max(abs(balance), total_operating_drawn, *totals.values()) > _MAX_SAFE_KRW:
            raise ValueError("운영계정 합계가 정확하게 표시할 수 있는 원 단위 범위를 벗어났습니다.")
        shortfall = max(0, -balance)
        if shortfall and first_shortfall is None:
            first_shortfall = day
        peak_shortfall = max(peak_shortfall, shortfall)
        ledger.append({"date": day, "openingCash": opening, **totals,
                       "closingCash": balance, "shortfall": shortfall})

    return {
        "summary": {
            "firstOperatingShortfallDate": first_shortfall,
            "peakOperatingShortfall": peak_shortfall,
            "endingOperatingCash": balance,
            "totalOperatingDrawn": total_operating_drawn,
            "pendingOperatingMovementCount": sum(day > as_of for _, day in movements),
            "pendingOperatingDrawCount": sum(day > as_of for _, day in draw_keys),
            **{key: result["summary"][key] for key in (
                "totalDrawn", "totalInterestAccrued", "peakMaturityShortfall",
            )},
        },
        "operatingLedger": ledger,
        "draws": operating_draws,
    }


def run_permit_schedule_review(
    assumptions: dict,
    selection: PermitScheduleReview,
    sources: dict[str, dict],
    draw_conditions: DrawConditionReview | None = None,
) -> tuple[dict, dict, dict, dict | None, dict]:
    """Evaluate the same explicitly specified accounts at both permit dates.

    Return the two exact engine inputs, full baseline financing result and review,
    plus a comparison with only the dates and financial results needed here.
    """
    delay = _permit_delay(selection)
    baseline = deepcopy(assumptions)
    baseline_draw_review = None
    if draw_conditions is not None:
        baseline, baseline_draw_review = prepare_draw_condition_review(assumptions, draw_conditions, sources)
    baseline_result = run_dated_financing(baseline)

    # Start from the user's original flags to re-evaluate date-sensitive conditions.
    revised, shifted_dates, moved_draws = _revised_financing(assumptions, selection.operatingDraws, delay)
    revised_draw_review = None
    if draw_conditions is not None:
        conditions = _revised_draw_conditions(draw_conditions, shifted_dates)
        revised, revised_draw_review = prepare_draw_condition_review(revised, conditions, sources)
    revised_result = run_dated_financing(revised)

    permit_source = _resolve_source(selection.permitSource, sources) if selection.permitSource else None
    moved_payments = []
    revised_movements = []
    baseline_movements = [(row, row.date) for row in selection.operatingCashMovements]
    for row, baseline_date in baseline_movements:
        source = _resolve_source(row.source, sources) if row.source else None
        revised_date = _shifted_date(baseline_date, delay) if row.shiftWithPermit else baseline_date
        revised_movements.append((row, revised_date))
        if row.shiftWithPermit:
            moved_payments.append({
                "movementId": row.movementId, "label": row.label, "amount": row.amount,
                "baselineDate": baseline_date, "revisedDate": revised_date,
                **({"source": source} if source else {}),
            })

    baseline_draw_keys = {row.key() for row in selection.operatingDraws}
    revised_draw_keys = {(tranche, shifted_dates.get((tranche, day), day)) for tranche, day in baseline_draw_keys}
    as_of = baseline_result["asOfDate"]
    all_dates = {as_of, selection.baselinePermitDate, selection.revisedPermitDate,
                 *(day for _, day in baseline_movements + revised_movements),
                 *(day for _, day in baseline_draw_keys | revised_draw_keys)}
    if (date.fromisoformat(max(all_dates)) - date.fromisoformat(min(all_dates))).days > MAX_MODEL_DAYS:
        raise ValueError("인허가일과 운영계정 분석 일정은 50년 범위 안으로 입력하세요.")

    opening = selection.openingOperatingCash
    comparison = {
        "schemaVersion": PERMIT_SCHEDULE_VERSION,
        "baselinePermitDate": selection.baselinePermitDate,
        "revisedPermitDate": selection.revisedPermitDate,
        "delayDays": delay.days,
        "asOfDate": as_of,
        **({"permitSource": permit_source} if permit_source else {}),
        "movedPayments": moved_payments,
        "movedDraws": moved_draws,
        "baseline": _operating_case(opening, baseline_movements, baseline_draw_keys, baseline_result, baseline_draw_review),
        "revised": _operating_case(opening, revised_movements, revised_draw_keys, revised_result, revised_draw_review),
        "analysisOnly": True,
        "reportEligible": False,
    }
    return baseline, revised, baseline_result, baseline_draw_review, comparison

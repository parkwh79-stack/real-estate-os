"""Bind project-scoped permit evidence to dated financing analysis inputs."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator


_DRAW_CONDITION_VERSION = "realytics-draw-condition-review-v1"
_MAX_REVIEW_CONDITIONS = 100
_MAX_ARCHIVES = 32
_ArchiveId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
_Location = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _calendar_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError as exc:
        raise ValueError("유효한 연-월-일 날짜를 입력하세요.") from exc


_IsoDate = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"), AfterValidator(_calendar_date)]


class _Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    archiveId: _ArchiveId
    location: _Location

    def key(self) -> tuple[str, str]:
        return self.archiveId, self.location


class _DatedEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    date: _IsoDate
    source: _Source


class _Condition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    agreement: _Source
    permitCondition: _Source
    fulfillment: _DatedEvidence | None = None
    lenderConfirmation: _DatedEvidence | None = None

    @model_validator(mode="after")
    def evidence_order(self) -> _Condition:
        agreement = self.agreement.key()
        permit_condition = self.permitCondition.key()
        if agreement == permit_condition:
            raise ValueError("약정 조항과 인허가 조건의 원본 위치를 각각 지정하세요.")
        if self.lenderConfirmation:
            earlier_sources = {agreement, permit_condition}
            if self.fulfillment:
                earlier_sources.add(self.fulfillment.source.key())
                if self.lenderConfirmation.date < self.fulfillment.date:
                    raise ValueError("대주 확인일은 인허가 이행일과 같거나 이후여야 합니다.")
            if self.lenderConfirmation.source.key() in earlier_sources:
                raise ValueError("대주 확인의 원본 위치를 별도로 지정하세요.")
        return self

    def sources(self) -> tuple[_Source, ...]:
        return (self.agreement, self.permitCondition, *(
            evidence.source for evidence in (self.fulfillment, self.lenderConfirmation) if evidence is not None
        ))


class _DrawBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    trancheId: Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"\S")]
    drawDate: _IsoDate
    conditions: list[_Condition] = Field(min_length=1, max_length=10)

    def key(self) -> tuple[str, str]:
        return self.trancheId, self.drawDate

    @model_validator(mode="after")
    def unique_condition_sources(self) -> _DrawBinding:
        condition_keys = {(condition.agreement.key(), condition.permitCondition.key()) for condition in self.conditions}
        if len(condition_keys) != len(self.conditions):
            raise ValueError("같은 인출 회차에 약정 조항과 인허가 위치가 같은 조건이 중복되었습니다.")
        return self


class DrawConditionReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    bindings: list[_DrawBinding] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def bound_and_unique(self) -> DrawConditionReview:
        if len({binding.key() for binding in self.bindings}) != len(self.bindings):
            raise ValueError("같은 대출의 같은 인출일은 하나의 검토 항목으로 연결하세요.")
        if sum(len(binding.conditions) for binding in self.bindings) > _MAX_REVIEW_CONDITIONS:
            raise ValueError(f"한 계산 실행에 인출 조건을 {_MAX_REVIEW_CONDITIONS}개까지 연결할 수 있습니다.")
        if len(draw_condition_archive_ids(self)) > _MAX_ARCHIVES:
            raise ValueError(f"한 계산 실행에 원본 문서를 {_MAX_ARCHIVES}개까지 연결할 수 있습니다.")
        return self


def draw_condition_archive_ids(selection: DrawConditionReview) -> set[str]:
    return {
        source.archiveId
        for binding in selection.bindings
        for condition in binding.conditions
        for source in condition.sources()
    }


def _target_draws(assumptions: dict, binding_keys: set[tuple[str, str]]) -> dict[tuple[str, str], dict]:
    tranches = assumptions.get("tranches")
    if not isinstance(tranches, list):
        raise ValueError("날짜별 금융 입력에서 대출 목록을 확인하세요.")

    target_tranches = {tranche_id for tranche_id, _ in binding_keys}
    seen_tranches = set()
    targets = {}
    for tranche in tranches:
        tranche_id = tranche.get("trancheId") if isinstance(tranche, dict) else None
        if not isinstance(tranche_id, str) or tranche_id not in target_tranches:
            continue
        if tranche_id in seen_tranches:
            raise ValueError("인출 조건을 연결할 대출 식별자가 중복되었습니다.")
        seen_tranches.add(tranche_id)
        draws = tranche.get("draws")
        if not isinstance(draws, list):
            raise ValueError("인출 조건을 연결할 대출의 날짜별 인출 목록을 확인하세요.")
        for draw in draws:
            draw_date = draw.get("date") if isinstance(draw, dict) else None
            if not isinstance(draw_date, str):
                continue
            key = (tranche_id, draw_date)
            if key not in binding_keys:
                continue
            if key in targets:
                raise ValueError("인출 조건을 연결할 대출에 같은 날 인출이 중복되었습니다.")
            if type(draw.get("conditionsMet")) is not bool:
                raise ValueError("연결할 각 인출의 나머지 선행조건 충족 여부를 확인하세요.")
            targets[key] = draw
    if targets.keys() != binding_keys:
        raise ValueError("연결할 대출 및 인출일이 날짜별 금융 입력에 있는지 확인하세요.")
    return targets


def _resolve_source(source: _Source, sources: dict[str, dict]) -> dict:
    resolved = sources.get(source.archiveId)
    if (not isinstance(resolved, dict) or resolved.get("archiveId") != source.archiveId
            or not isinstance(resolved.get("fileName"), str) or not resolved["fileName"].strip()):
        raise ValueError("현재 프로젝트의 보관 원본과 문서 위치를 확인하세요.")
    return {**source.model_dump(), "fileName": resolved["fileName"]}


def _resolve_dated_evidence(evidence: _DatedEvidence | None, sources: dict[str, dict]) -> dict | None:
    if evidence is None:
        return None
    return {"date": evidence.date, "source": _resolve_source(evidence.source, sources)}


def _condition_status(condition: _Condition, draw_date: str) -> str:
    if condition.fulfillment is None:
        return "fulfillment_missing"
    if condition.fulfillment.date > draw_date:
        return "fulfilled_after_draw"
    if condition.lenderConfirmation is None:
        return "lender_confirmation_missing"
    if condition.lenderConfirmation.date > draw_date:
        return "confirmed_after_draw"
    return "met"


def prepare_draw_condition_review(
    assumptions: dict, selection: DrawConditionReview, sources: dict[str, dict],
) -> tuple[dict, dict]:
    """Keep the analysis assumptions immutable and gate only the explicitly linked draws."""
    effective = deepcopy(assumptions)
    targets = _target_draws(effective, {binding.key() for binding in selection.bindings})
    bindings = []
    for binding in selection.bindings:
        conditions = [{
            "label": condition.label,
            "status": _condition_status(condition, binding.drawDate),
            "agreement": _resolve_source(condition.agreement, sources),
            "permitCondition": _resolve_source(condition.permitCondition, sources),
            "fulfillment": _resolve_dated_evidence(condition.fulfillment, sources),
            "lenderConfirmation": _resolve_dated_evidence(condition.lenderConfirmation, sources),
        } for condition in binding.conditions]
        draw = targets[binding.key()]
        other_conditions_met = draw["conditionsMet"]
        conditions_met = other_conditions_met and all(condition["status"] == "met" for condition in conditions)
        draw["conditionsMet"] = conditions_met
        bindings.append({
            "trancheId": binding.trancheId,
            "drawDate": binding.drawDate,
            "status": "met" if conditions_met else "blocked",
            "otherConditionsMet": other_conditions_met,
            "conditions": conditions,
        })
    return effective, {
        "schemaVersion": _DRAW_CONDITION_VERSION,
        "bindings": bindings,
        "analysisOnly": True,
        "reportEligible": False,
    }

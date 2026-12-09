"""Borrower-authored plans with a frozen summary of one saved cash-flow run."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from use_cases.cash_flow_comparison import content_hash, run_issues, run_summary


SCHEMA_VERSION = "realytics-developer-business-plan-v1"
SECTIONS = {
    "overview": "사업 개요",
    "landAndPermits": "토지 확보·인허가 계획",
    "productAndMarket": "상품기획·분양 전략",
    "schedule": "시공·사업 일정",
    "funding": "사업수지·자금조달 계획",
    "risks": "위험과 보완 계획",
}
FINANCIAL_FIELDS = {
    "totalRevenue": "총매출",
    "totalProjectCost": "총사업비",
    "totalPfDraw": "PF 인출 합계",
    "endingCash": "종료 잔액",
    "maxMinus": "최대 자금 부족액",
}
PLAN_NOTICE = "시행사 작성 검토본입니다. 계산 요약은 선택한 저장 실행 기준이며, 인허가와 금융 심사는 별도로 진행합니다."
Hash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
XML_TEXT = r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]*$"
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4500, pattern=XML_TEXT)]


class PlanCalculationChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    calculationRunId: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    inputHash: Hash
    resultHash: Hash


class DeveloperPlanEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expectedRevisionHash: Hash | None
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=XML_TEXT)]
    sections: dict[str, Text] = Field(max_length=len(SECTIONS))
    calculationBasis: PlanCalculationChoice | None = None


def developer_plan_calculation(run: dict) -> dict | None:
    if run_issues(run):
        return None
    from use_cases.statutory_cost_selection import statutory_cost_calendar_base_month

    summary = run_summary(run)
    result = run["resultSnapshot"]
    period = summary["period"]
    if period["axis"] != "source_sequence":
        base_month = statutory_cost_calendar_base_month(run["inputSnapshot"])
        period = {**period, "baseMonth": base_month, "axis": "calendar" if base_month else "relative"}
    metrics = {key: result["summary"].get(key) for key in FINANCIAL_FIELDS}
    if metrics["maxMinus"] is not None:
        metrics["maxMinus"] = abs(metrics["maxMinus"])
    return {
        "calculationRunId": run["calculationRunId"],
        "inputHash": summary["inputHash"],
        "resultHash": summary["resultHash"],
        "createdAt": summary["createdAt"],
        "label": summary["label"],
        "period": period,
        "analysisOnly": any(isinstance(source, dict) and
                            (source.get("analysisOnly") is True or source.get("reportEligible") is False)
                            for source in (run, result, summary["sourceMetadata"], result.get("sourceMetadata"))),
        "metrics": metrics,
    }


def build_developer_plan(edit: DeveloperPlanEdit, calculation: dict | None, revision: int) -> dict:
    if set(edit.sections) - SECTIONS.keys():
        raise ValueError("지원하는 사업계획서 항목만 입력해 주세요.")
    if edit.calculationBasis and (
        not calculation or any(calculation[key] != value for key, value in edit.calculationBasis.model_dump().items())
    ):
        raise ValueError("선택 계산의 저장 입력·결과를 확인할 수 없습니다. 계산을 다시 선택해 주세요.")
    draft = {
        "schemaVersion": SCHEMA_VERSION,
        "title": edit.title,
        "sections": {key: edit.sections.get(key, "") for key in SECTIONS},
        "calculationBasis": calculation,
        "revision": revision,
        "savedAt": datetime.now(timezone.utc).isoformat(),
    }
    return {**draft, "revisionHash": content_hash(draft)}


def developer_plan_export_record(project_id: str, draft: dict) -> dict:
    labels = {**SECTIONS, "calculationBasis": "저장 계산과 근거"}
    sections = {key: (draft["sections"].get(key) or "작성 전").splitlines() for key in SECTIONS}
    basis = draft.get("calculationBasis")
    if basis:
        period = basis["period"]
        sections["calculationBasis"] = {
            "계산 기록": basis["calculationRunId"],
            "계산 시각": basis["createdAt"] or "미기록",
            "입력 검증값": basis["inputHash"],
            "결과 검증값": basis["resultHash"],
            "기준": "분석용 계산" if basis["analysisOnly"] else "저장된 사업수지 검토 계산",
            "달력 기준월": period["baseMonth"] or "미확인",
            "기간 수": period["rowCount"],
            **{label: f"{value:,.0f}원" if value is not None else "미확인"
               for key, label in FINANCIAL_FIELDS.items() if (value := basis["metrics"].get(key)) is None
               or isinstance(value, (int, float))},
        }
    else:
        sections["calculationBasis"] = ["연결된 계산이 없습니다."]
    return {
        "report_id": f"business-plan-{project_id}",
        "version": draft["revision"],
        "title": draft["title"],
        "report": {
            "schemaVersion": SCHEMA_VERSION,
            "sectionOrder": [{"index": index, "key": key, "title": title}
                             for index, (key, title) in enumerate(labels.items(), start=1)],
            "sections": sections,
        },
    }

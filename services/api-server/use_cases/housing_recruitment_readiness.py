"""Read-only review of the sourced housing recruitment timeline."""

from __future__ import annotations

from datetime import date
from typing import Any

from agents.legal_permit_route import classify_permit_use


# Each field is sourced from a separately reviewed primary project document.
RECRUITMENT_ROUTE_VALUES = ("ordinary_concurrent", "construction_progress", "special")
RECRUITMENT_FIELDS = {
    "route": ("legal.recruitment.route", "적용할 입주자모집 경로"),
    "startReportAccepted": ("legal.recruitment.start_report_accepted_date", "착공신고필증 또는 착공신고 수리 통지"),
    "startConfirmed": ("legal.recruitment.start_confirmed_date", "승인권자의 착공 확인"),
    "siteRightSecured": ("legal.recruitment.site_right_secured_date", "대지 소유권 확보 근거"),
    "guaranteeEffective": ("legal.recruitment.guarantee_effective_date", "분양보증서 및 보증 개시일"),
    "recruitmentApproved": ("legal.recruitment.recruitment_approved_date", "입주자모집 승인 문서"),
    "recruitmentNotice": ("legal.recruitment.notice_date", "입주자모집공고 원본"),
}
RECRUITMENT_FIELD_KEYS = frozenset(field for field, _ in RECRUITMENT_FIELDS.values())

# File metadata identifies documents for review only. It never verifies facts.
_RECRUITMENT_DOCUMENT_TYPES = {
    "housing_recruitment_route", "construction_start_report_acceptance", "construction_start_confirmation",
    "housing_site_title", "housing_sale_guarantee", "housing_recruitment_approval",
    "housing_recruitment_notice",
}
_RECRUITMENT_DOCUMENT_LABELS = (
    "착공신고필증", "착공신고수리", "착공확인", "분양보증", "입주자모집",
)
_REFERENCES = (
    {
        "title": "주택법 제16조",
        "url": "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lsJoLnkSeq=1034005181",
        "scope": "사업계획승인 대상의 착공신고와 수리",
    },
    {
        "title": "주택공급에 관한 규칙 제15조·제16조·제18조·제20조",
        "url": "https://www.law.go.kr/LSW/lsLinkCommonInfo.do?lspttninfSeq=123621",
        "scope": "착공과 동시 모집 요건, 공정 이후 모집, 특례, 모집 승인",
    },
)
_LIMITED_ROUTE_CHECKS = {
    "construction_progress": "공정확인서, 보증 요건, 제재에 따른 별도 모집 시기를 확인하세요.",
    "special": "공급 주체·주택 유형과 해당 특례의 적용 조문을 확인하세요.",
}


def is_recruitment_document(document: dict[str, Any]) -> bool:
    kind = str(document.get("documentType") or document.get("document_type") or "").strip().casefold()
    name = str(document.get("originalFileName") or document.get("fileName") or "")
    compact_name = "".join(name.split())
    return kind in _RECRUITMENT_DOCUMENT_TYPES or any(label in compact_name for label in _RECRUITMENT_DOCUMENT_LABELS)


def _calendar_day(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return None
    return value if parsed.isoformat() == value else None


def _project_evidence(documents: list[dict[str, Any]]) -> dict[str, dict]:
    supported: dict[str, dict] = {}
    for key, (field, label) in RECRUITMENT_FIELDS.items():
        sources = []
        for document in documents:
            item = document.get("recruitmentEvidence") or {}
            locator = document.get("sourceLocator") or {}
            value = item.get("value")
            if (
                document.get("verificationStatus") == "human_reviewed"
                and document.get("evidenceStage") == "approved"
                and item.get("fieldKey") == field
                and (value in RECRUITMENT_ROUTE_VALUES if key == "route" else _calendar_day(value) is not None)
                and all(document.get(identity) for identity in ("snapshotId", "candidateId", "reviewDecisionId"))
                and locator.get("sourceDocumentId") and locator.get("contentHash")
                and (type(locator.get("pageNumber")) is int and locator["pageNumber"] > 0
                     or bool(locator.get("sheetName") and locator.get("cell")))
            ):
                sources.append({
                    "value": value,
                    "locator": locator.copy(),
                    "snapshotId": document["snapshotId"],
                    "candidateId": document["candidateId"],
                    "reviewDecisionId": document["reviewDecisionId"],
                })
        values = {row["value"] for row in sources}
        supported[key] = {
            "label": label,
            "value": next(iter(values)) if len(values) == 1 else None,
            "status": "confirmed" if len(values) == 1 else "conflict" if values else "unconfirmed",
            "sources": sources,
        }
    return supported


def _chronology(evidence: dict[str, dict]) -> list[dict]:
    dates = {key: item["value"] for key, item in evidence.items()}
    pairs = (
        ("startReportAccepted", "startConfirmed"),
        ("startConfirmed", "recruitmentNotice"),
        ("siteRightSecured", "recruitmentNotice"),
        ("guaranteeEffective", "recruitmentNotice"),
        ("recruitmentApproved", "recruitmentNotice"),
    )
    return [
        {"before": first, "after": second}
        for first, second in pairs
        if dates[first] and dates[second] and dates[first] > dates[second]
    ]


def evaluate_recruitment_readiness(
    project: dict[str, Any],
    permit_documents: list[dict[str, Any]],
    *,
    assumed_recruitment_date: str | None = None,
    permit_evidence_status: str | None = None,
) -> dict[str, Any]:
    """Compare dates after repository-scoped approval of original evidence."""
    assumption = _calendar_day(assumed_recruitment_date)
    if assumed_recruitment_date is not None and assumption is None:
        raise ValueError("가정 모집일을 연-월-일로 입력하세요.")
    evidence = _project_evidence(permit_documents)
    if permit_evidence_status == "authority_unavailable":
        evidence = _project_evidence([])
    use = classify_permit_use(project)
    route = evidence["route"]["value"] or "unknown"
    scope_review = use in {"mixed_use", "officetel", "non_housing"}
    conflict = any(item["status"] == "conflict" for item in evidence.values())
    missing = [
        {"key": key, "label": evidence[key]["label"]}
        for key in (RECRUITMENT_FIELDS if route == "ordinary_concurrent" and not scope_review else ("route",))
        if evidence[key]["status"] == "unconfirmed"
    ]
    issues = _chronology(evidence) if route == "ordinary_concurrent" and not scope_review else []
    if permit_evidence_status == "authority_unavailable":
        status, message = "evidence_unconfirmed", "보관된 착공·모집 근거를 조회하지 못했습니다. 잠시 후 다시 확인하세요."
    elif conflict:
        status, message = "review_required", "같은 사건에 승인된 근거가 서로 다릅니다. 원본과 적용 대상을 대조하세요."
    elif scope_review:
        status, message = "review_required", "사업의 주택·비주택 구분과 적용할 모집 경로를 먼저 확인하세요."
    elif route in {"construction_progress", "special"}:
        status, message = "review_required", _LIMITED_ROUTE_CHECKS[route]
    elif issues:
        status, message = "chronology_conflict", "착공·보증·모집 일정의 선후 관계를 원본에서 다시 확인하세요."
    elif missing:
        status, message = "evidence_unconfirmed", "착공·모집 일정을 확인할 근거가 남아 있습니다."
    else:
        status, message = "evidence_consistent", "연결된 근거의 날짜 순서를 확인했습니다. 적용 요건은 별도 검토가 필요합니다."
    documented_start = evidence["startConfirmed"]["value"]
    return {
        "status": status,
        "message": message,
        "route": route,
        "useClassification": use,
        "evidence": evidence,
        "missingEvidence": missing,
        "chronologyIssues": issues,
        "legalReferences": [item.copy() for item in _REFERENCES],
        "analysisOnly": True,
        "decisionEligible": False,
        "scenario": {
            "assumedRecruitmentDate": assumption,
            "analysisOnly": True,
            "decisionEligible": False,
            "beforeDocumentedStart": assumption < documented_start if documented_start else None,
        } if assumption else None,
    }

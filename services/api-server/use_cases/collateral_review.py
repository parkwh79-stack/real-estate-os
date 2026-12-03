"""Analysis-only reconciliation of the lender and appraisal parcel lists."""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

from db.repositories.source_document_repository import SourceDocumentRepository
from domains.feasibility.regulatory import is_excluded_parcel, regulatory_parcels
from use_cases.parcel_pnu_resolution import parcel_pnu


COLLATERAL_REVIEW_VERSION = "realytics-collateral-review-v1"
_SHA256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
_PNU = Annotated[str, StringConstraints(pattern=r"^[0-9]{10}[12][0-9]{8}$")]
_LedgerStatus = Literal["included", "excluded", "unlisted", "duplicate"]


class CollateralSourceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    archiveId: _SHA256
    location: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    pnus: list[_PNU] = Field(min_length=1, max_length=1_000)

    @field_validator("pnus")
    @classmethod
    def unique_parcels(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("같은 문서 목록에 중복된 PNU가 있습니다.")
        return sorted(value)


class CollateralAppraisalSelection(CollateralSourceSelection):
    valuationDate: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    amountKrw: Annotated[int, Field(gt=0, le=1_000_000_000_000_000)] | None = None

    @field_validator("valuationDate")
    @classmethod
    def calendar_date(cls, value: str) -> str:
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError as exc:
            raise ValueError("평가 기준일을 유효한 연-월-일로 입력하세요.") from exc


class CollateralReviewSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    lender: CollateralSourceSelection
    appraisal: CollateralAppraisalSelection

    @model_validator(mode="after")
    def distinct_evidence_locations(self) -> CollateralReviewSelection:
        if (self.lender.archiveId, self.lender.location) == (self.appraisal.archiveId, self.appraisal.location):
            raise ValueError("대주 담보목록과 감정평가서의 원본 위치를 각각 지정하세요.")
        return self


class CollateralAppraisalPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    mode: Literal["appraisal_only"]
    appraisal: CollateralSourceSelection


class CollateralReviewSave(CollateralReviewSelection):
    expectedReviewHash: _SHA256
    previousReviewHash: _SHA256 | None


def _source_evidence(selection: CollateralSourceSelection, sources: dict[str, dict]) -> dict:
    scope = sources.get(selection.archiveId)
    if (not isinstance(scope, dict) or scope.get("archiveId") != selection.archiveId
            or not isinstance(scope.get("fileName"), str) or not scope["fileName"].strip()):
        raise ValueError("현재 프로젝트의 보관 원본 문서를 확인하세요.")
    return {**selection.model_dump(), "fileName": scope["fileName"]}


def _ledger_scope(project: dict, relevant_pnus: set[str]) -> dict[str, _LedgerStatus]:
    scope: dict[str, _LedgerStatus] = {}
    for parcel in regulatory_parcels(project):
        pnu = parcel_pnu(parcel)
        if pnu not in relevant_pnus:
            continue
        if pnu in scope:
            scope[pnu] = "duplicate"
        else:
            scope[pnu] = "excluded" if is_excluded_parcel(parcel) else "included"
    return scope


def _project_id(project: dict) -> str:
    identity = project.get("project")
    project_id = project.get("id") or (identity.get("id") if isinstance(identity, dict) else None)
    return str(project_id) if project_id is not None else ""


def build_collateral_review(project: dict, selection: CollateralReviewSelection, sources: dict[str, dict]) -> dict:
    """Reconcile only the cadastral identities selected from protected originals."""
    lender = _source_evidence(selection.lender, sources)
    appraisal = _source_evidence(selection.appraisal, sources)
    lender_pnus = set(selection.lender.pnus)
    appraisal_pnus = set(selection.appraisal.pnus)
    requested_pnus = lender_pnus | appraisal_pnus
    ledger = _ledger_scope(project, requested_pnus)
    rows = [
        {"pnu": pnu, "ledgerStatus": ledger.get(pnu, "unlisted"),
         "inLender": pnu in lender_pnus, "inAppraisal": pnu in appraisal_pnus}
        for pnu in sorted(requested_pnus)
    ]
    matched = lender_pnus == appraisal_pnus and all(row["ledgerStatus"] == "included" for row in rows)
    review = {
        "schemaVersion": COLLATERAL_REVIEW_VERSION,
        "status": "matched" if matched else "needs_review",
        "lender": lender,
        "appraisal": appraisal,
        "rows": rows,
        "analysisOnly": True,
        "reportEligible": False,
    }
    basis = json.dumps({**review, "projectId": _project_id(project)},
                       sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return {**review, "reviewHash": sha256(basis.encode("utf-8")).hexdigest()}


def build_appraisal_scope_preview(
    project: dict, selection: CollateralAppraisalPreview, sources: dict[str, dict],
) -> dict:
    """Compare the selected appraisal scope with the ledger before receiving the lender list."""
    appraisal = _source_evidence(selection.appraisal, sources)
    pnus = selection.appraisal.pnus
    ledger = _ledger_scope(project, set(pnus))
    return {
        "schemaVersion": COLLATERAL_REVIEW_VERSION,
        "status": "appraisal_only",
        "appraisal": appraisal,
        "rows": [
            {"pnu": pnu, "ledgerStatus": ledger.get(pnu, "unlisted"), "inAppraisal": True}
            for pnu in pnus
        ],
        "analysisOnly": True,
        "reportEligible": False,
    }


def is_collateral_review_current(project: dict, saved: dict) -> bool:
    """Recheck a server-owned review against the project's current ledger projection.

    Confirm the selected archive attachments in the passed project record. Object
    availability requires separate verification at the archive boundary.
    """
    try:
        lender, appraisal = saved["lender"], saved["appraisal"]
        selection = CollateralReviewSelection(
            lender={key: lender[key] for key in ("archiveId", "location", "pnus")},
            appraisal={**{key: appraisal[key] for key in ("archiveId", "location", "pnus", "valuationDate")},
                       "amountKrw": appraisal.get("amountKrw")},
        )
        project_id = _project_id(project)
        repository = SourceDocumentRepository({project_id: project}, lambda: None)
        bound_sources = {}
        for archive_id in {selection.lender.archiveId, selection.appraisal.archiveId}:
            document = repository.find_by_archive_id(project_id, archive_id)
            if document is None:
                return False
            bound_sources[archive_id] = {
                "archiveId": archive_id, "fileName": document.get("originalFileName") or "보관 원본",
            }
        current = build_collateral_review(project, selection, bound_sources)
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
    return all(saved.get(field) == value for field, value in current.items())

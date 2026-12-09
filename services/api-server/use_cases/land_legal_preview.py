"""Compact, deterministic projection of an on-screen land/legal review."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from typing import Any

from integrations.eum_land_use import fetch_parcel_identity_preview
from integrations.land_data_connectors import LandDataConnectorRouter
from integrations.vworld import build_pnu, fetch_parcel_by_pnu
from use_cases.parcel_pnu_resolution import (
    canonical_project_parcel_rows, parcel_lookup_address, representative_jibun_address,
)


PARCEL_BATCH_SIZE = 5
PREVIEW_LOCATOR_KEYS = (
    "sourceType", "sourceDocumentId", "sourceUrl", "apiRowId", "evidenceId",
    "pageNumber", "sheetName", "cell", "rowNumber",
)


def _fields(value: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value[key] for key in keys if key in value}


def compact_land_legal_review(review: dict[str, Any]) -> dict[str, Any]:
    analysis = review.get("developabilityAnalysis") or {}
    permit = analysis.get("permitRouteReview") or {}
    height = analysis.get("heightReview") or {}
    return {
        "permit": {
            **_fields(permit, "useClassification", "plannedDate", "approvalEvidenceStatus"),
            "routes": [_fields(route, "code", "label", "lawBasis") for route in permit.get("routes") or []],
            "approvalDocumentLocators": [
                _fields(source, "route", "sourceDocumentId", "pageNumber", "sheetName", "cell")
                for source in permit.get("approvalDocumentLocators") or []
            ],
        },
        "height": _fields(height, "jurisdictionCandidate", "plannedHeightM", "candidateLimitM", "confirmedLimitM"),
        "parcels": [
            {
                **_fields(parcel, "parcelIndex", "parcelLabel", "pnu", "zoning", "districtUnitPlan"),
                "sourceLocator": _fields(parcel.get("sourceLocator") or {}, "sourceType", "sourceDocumentId", "apiRowId", "evidenceId", "pageNumber", "sheetName", "cell"),
            }
            for parcel in height.get("parcelReviews") or []
        ],
    }


def compact_review_hash(value: dict[str, Any]) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class ParcelPreviewBatch:
    revision: str
    indexes: tuple[int, ...]
    total: int
    next_offset: int | None
    scope: str = "registered_ledger"


class StaleParcelPreview(ValueError):
    """The project parcels changed since the caller began previewing."""


def manual_pnu_preview_project(project_id: str, pnus: Any, *, allow_eum_address: bool = False) -> dict[str, Any]:
    """Create a disposable ledger from exact public cadastral matches."""
    if (
        not isinstance(pnus, list) or not 1 <= len(pnus) <= PARCEL_BATCH_SIZE
        or any(not isinstance(pnu, str) or not re.fullmatch(r"[0-9]{10}[12][0-9]{8}", pnu) for pnu in pnus)
        or len(set(pnus)) != len(pnus)
    ):
        raise ValueError("Invalid PNU list")
    with ThreadPoolExecutor(max_workers=PARCEL_BATCH_SIZE) as pool:
        rows = list(pool.map(
            lambda pnu: _manual_parcel_row(pnu, allow_eum_address=allow_eum_address), pnus,
        ))
    addresses = [row["addressFragment"] for row in rows if row.get("addressFragment")]
    jurisdictions = {row["pnu"][:5] for row in rows if row.get("pnu")}
    return {
        "project": {"id": project_id},
        "land": {"address": addresses[0]} if addresses and len(jurisdictions) == 1 else {},
        "landLedger": {"parcels": rows},
    }


def _manual_parcel_row(pnu: str, *, allow_eum_address: bool) -> dict[str, Any]:
    parcel, diagnostic = fetch_parcel_by_pnu(pnu, timeout=2.0)
    parcel = parcel or {}
    if allow_eum_address and not parcel and diagnostic.get("status") in {"error", "skipped", "not_found"}:
        match = fetch_parcel_identity_preview(pnu, timeout=5.0)
        if match:
            return {
                "requestedPnu": pnu, "pnu": match["pnu"], "addressFragment": match["address"],
                "lotNumber": match["lotNumber"], "pnuMatchMethod": "manual_pnu_exact",
                "pnuResolution": {
                    "status": "resolved", "lotVerification": "verified", "resolvedAddress": match["address"],
                    "sourceScope": "address_identity", "source": "국토교통부 토지이음", "sourceUrl": match["sourceUrl"],
                },
                "parcelSourceLocators": [{"sourceType": "api_row", "apiRowId": pnu, "sourceUrl": match["sourceUrl"]}],
            }
    address = str(parcel.get("addr") or parcel.get("cadastralAddress") or "").strip()
    lot = str(parcel.get("jibun") or "").strip()
    source = f"vworld:{pnu}:LP_PA_CBND_BUBUN"
    if not address or not lot:
        characteristics = LandDataConnectorRouter().lookup_parcel_address(pnu, timeout_seconds=2.0)
        if characteristics and characteristics.get("pnu") == pnu:
            dong = str(characteristics.get("legalDongName") or "").strip()
            lot = str(characteristics.get("lotNumber") or "").strip()
            address = f"{dong} {lot}" if dong and lot else ""
            parcel = characteristics
            source = characteristics.get("sourceUrlOrEvidenceId")
    address_lot = re.search(r"(?:^|\s)((?:산\s*)?[0-9]+(?:\s*-\s*[0-9]+)?)$", address)
    stated_lot = re.sub(r"\s+", "", address_lot[1]) if address_lot else ""
    if address and lot and not stated_lot:
        address = f"{address} {lot}"
    row: dict[str, Any] = {"requestedPnu": pnu}
    if str(parcel.get("pnu") or "").strip() != pnu:
        reason = "manual_pnu_mismatch" if parcel else {
            "pnu_mismatch": "manual_pnu_mismatch",
            "not_found": "manual_pnu_not_found",
            "skipped": "manual_pnu_source_unavailable",
        }.get(diagnostic.get("status"), "manual_pnu_lookup_failed")
    elif not address or not lot or not parcel_lookup_address({"addressFragment": address, "lotNumber": lot}, ""):
        reason = "manual_pnu_address_unavailable"
    elif build_pnu(pnu[:10], lot) != pnu or (stated_lot and build_pnu(pnu[:10], stated_lot) != pnu):
        reason = "manual_pnu_address_mismatch"
    else:
        return {
            **row,
            "pnu": pnu,
            "addressFragment": address,
            "lotNumber": lot,
            "pnuMatchMethod": "manual_pnu_exact",
            "pnuResolution": {"status": "resolved", "lotVerification": "verified", "resolvedAddress": address},
            "parcelSourceLocators": [{"sourceType": "api_row", "apiRowId": pnu, "sourceUrl": source}],
        }
    return {**row, "pnuResolution": {"status": "unresolved", "reason": reason}}


def with_mined_representative_address(
    project_id: str, project: dict[str, Any], *, ocr_deadline: float | None = None,
) -> dict[str, Any]:
    """Preview a classified original's text address without saving or approving it."""
    land = project.get("land")
    land = land if isinstance(land, dict) else {}
    if land.get("address") or canonical_project_parcel_rows(project):
        return project

    from use_cases.address_mining import mine_project_address

    candidate = mine_project_address(
        project_id, project, representative_only=True, allow_ocr=True, ocr_deadline=ocr_deadline,
    )
    if not candidate:
        return project
    address = candidate["address"]
    provenance = candidate["provenance"]
    return {**project, "land": {
        **land,
        "address": address,
        "addressDocumentLocator": _document_address_locator(provenance, address),
    }}


def _document_address_locator(provenance: dict[str, Any], address: str) -> dict[str, Any]:
    return {
        "sourceType": "document_page_ocr" if provenance.get("source") == "document_ocr" else "document_page",
        "sourceDocumentId": provenance["sourceDocumentId"],
        "pageNumber": provenance["pageNumber"],
        "reference": address,
    }


def with_mined_parcel_candidates(project_id: str, project: dict[str, Any]) -> dict[str, Any]:
    """Keep classified-document address hits separate from registered land scope."""
    from use_cases.address_mining import mine_project_address_candidates

    known_rows = canonical_project_parcel_rows(project)
    if any(row.get("parcelScope") != "representative_address" for row in known_rows):
        return project
    references = mine_project_address_candidates(project_id, project, representative_only=True, allow_ocr=not known_rows)
    candidate_rows = list(known_rows)
    for entry in references:
        parsed = representative_jibun_address(entry["address"])
        if parsed is None:
            continue
        address, lot = parsed
        candidate_rows.append({
            "addressFragment": address,
            "lotNumber": lot,
            "parcelScope": "document_address_candidate",
            "parcelSourceLocators": [_document_address_locator(entry["provenance"], address)],
        })
    if len(candidate_rows) == len(known_rows):
        return project
    ledger = project.get("landLedger")
    projection = {**project, "landLedger": {**(ledger if isinstance(ledger, dict) else {}), "parcels": candidate_rows}}
    grouped = canonical_project_parcel_rows(projection)
    if len(grouped) == 1:
        grouped[0]["parcelScope"] = "representative_address"
    elif grouped:
        for row in grouped:
            row["parcelScope"] = "document_address_candidate"
    projection["landLedger"]["parcels"] = grouped
    return projection


def parcel_preview_batch(project_id: str, project: dict[str, Any], inputs: dict[str, Any]) -> ParcelPreviewBatch:
    rows = canonical_project_parcel_rows(project)
    land = project.get("land") or {}
    revision = compact_review_hash({
        "projectId": project_id,
        "address": land.get("address") if isinstance(land, dict) else None,
        "parcels": rows,
    })
    expected = inputs.get("parcelRevision")
    if expected is not None and (
        not isinstance(expected, str) or len(expected) != 64
        or any(char not in "0123456789abcdef" for char in expected)
    ):
        raise ValueError("Invalid parcel revision")
    if expected is not None and expected != revision:
        raise StaleParcelPreview("Project parcels changed")

    total = len(rows)
    scope = (
        "no_parcels" if not rows
        else "manual_selection" if all(row.get("requestedPnu") for row in rows)
        else "representative_address" if all(row.get("parcelScope") == "representative_address" for row in rows)
        else "document_address_candidates" if any(row.get("parcelScope") == "document_address_candidate" for row in rows)
        else "registered_ledger"
    )
    requested_indexes = inputs.get("parcelIndexes")
    offset = inputs.get("parcelOffset", 0)
    if requested_indexes is not None:
        if (
            "parcelOffset" in inputs or expected is None
            or not isinstance(requested_indexes, list)
            or not 1 <= len(requested_indexes) <= PARCEL_BATCH_SIZE
            or any(type(index) is not int or not 1 <= index <= total for index in requested_indexes)
            or len(set(requested_indexes)) != len(requested_indexes)
        ):
            raise ValueError("Invalid parcel indexes")
        return ParcelPreviewBatch(revision, tuple(sorted(requested_indexes)), total, None, scope)

    if (
        type(offset) is not int or offset < 0
        or (offset != 0 and (expected is None or offset >= total))
    ):
        raise ValueError("Invalid parcel offset")
    end = min(total, offset + PARCEL_BATCH_SIZE)
    return ParcelPreviewBatch(revision, tuple(range(offset + 1, end + 1)), total, end if end < total else None, scope)


def compact_land_legal_preview(result: dict[str, Any]) -> dict[str, Any]:
    """Bind saved selections to the exact parcel page that was reviewed."""
    compact = compact_land_legal_review(result["legalReview"])
    batch = result["parcelBatch"]
    rows = {row["parcelIndex"]: row for row in batch["rows"]}
    # Bind public rows and statuses without including ephemeral lookup timings.
    compact["parcelBatch"] = {
        "parcelRevision": batch["parcelRevision"],
        "rows": [
            _fields(row, "parcelIndex", "status", "landUseStatus", "pnu", "pnuEvidenceScope", "zoning", "districtUnitPlan")
            for row in rows.values()
        ],
    }
    compact["parcels"] = [
        {
            **_fields(row, "parcelIndex", "parcelLabel", "pnu", "pnuEvidenceScope", "zoning", "districtUnitPlan"),
            "sourceLocator": _fields(row.get("landUseSourceLocator") or {}, *PREVIEW_LOCATOR_KEYS),
            "sourceLocators": [
                _fields(locator, *PREVIEW_LOCATOR_KEYS)
                for locator in row["sourceLocators"]
            ],
        }
        for row in rows.values() if row["status"] == "confirmed"
    ]
    return compact

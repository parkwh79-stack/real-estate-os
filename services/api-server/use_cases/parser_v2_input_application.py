"""Explicit application of approved project, site and planning inputs.

The snapshot and its effective validity are read under the same Parser V2
project advisory lock as approval writes. The project patch, immutable source
bindings and application receipt commit together through the existing CAS repo.
No financial, parcel-entity, legal-opinion or whole-Pod approval is implied.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Callable, Literal, Mapping

from parsing_platform.field_registry import FIELD_REGISTRY_VERSION, validate_candidate_against_registry
from use_cases.parser_v2_records import ParserV2ApprovalError, ParserV2RecordStore, approved_input_snapshot_wire_payload

SCHEMA = "realytics-parser-input-application-v1"
ProjectInputKey = Literal["project.name", "land.address", "land.area_sqm", "regulation.applied_far", "regulation.applied_bcr"]
PLANNING_FIELDS = {"regulation.applied_far", "regulation.applied_bcr"}
# Legal limits require the separate parcel and regulatory approval workflow.
TARGETS: dict[ProjectInputKey, tuple[str, str]] = {
    "project.name": ("project", "name"),
    "land.address": ("land", "address"),
    "land.area_sqm": ("land", "area_sqm"),
    "regulation.applied_far": ("regulation", "applied_far"),
    "regulation.applied_bcr": ("regulation", "applied_bcr"),
}
_PLANNING_BASIS_KEYS = (
    "regulatoryBasis", "sourceSiteAddress", "sourceSitePnu", "sourceAreaBasis",
    "sourceDenominatorAreaSqm", "sourceNumeratorAreaSqm", "sourceAsOfDate",
)


def _address_key(address: Any) -> str | None:
    from use_cases.parcel_pnu_resolution import representative_jibun_address

    identity = representative_jibun_address(address)
    if identity is None:
        return None
    return re.sub(r"^서울(?:특별시|시)? ", "서울 ", identity[0])


def _planning_block(basis: Mapping[str, Any], land: Mapping[str, Any]) -> str | None:
    if basis.get("regulatoryBasis") not in {"design", "approved_design"}:
        return "원본에서 계획값의 성격을 확인해 주세요."
    source_address = _address_key(basis.get("sourceSiteAddress"))
    target_address = _address_key(land.get("address"))
    source_pnu = str(basis.get("sourceSitePnu") or "")
    target_pnu = str(land.get("pnu") or land.get("primaryPnu") or "")
    address_match = bool(source_address and target_address and source_address == target_address)
    pnu_match = bool(re.fullmatch(r"[0-9]{19}", source_pnu) and target_pnu == source_pnu)
    if (source_address and target_address and not address_match) or (
        source_pnu and target_pnu and not pnu_match
    ):
        return "원본의 사업지 주소 또는 PNU가 현재 사업지와 다릅니다."
    if not (address_match or pnu_match):
        return "원본과 현재 사업지의 전체 지번 주소 또는 대표 PNU를 먼저 대조해 주세요."
    source_area = basis.get("sourceDenominatorAreaSqm")
    target_area = land.get("area_sqm")
    if (
        isinstance(source_area, (int, float)) and source_area > 0
        and isinstance(target_area, (int, float)) and target_area > 0
        and abs(source_area - target_area) > 0.01
    ):
        return "원본 수치의 산정 대지면적과 현재 입력 면적이 다릅니다. 원대지·실대지 기준을 대조해 주세요."
    return None


def current_planning_regulation(project: Mapping[str, Any]) -> tuple[dict, dict]:
    """Use adopted plans only at the site and area that were checked when applied."""
    regulation = dict(project.get("regulation") or {})
    bindings = project.get("parserApprovedInputBindings") or {}
    evidence = {}
    for field_key in sorted(PLANNING_FIELDS):
        field = TARGETS[field_key][1]
        binding = bindings.get(field_key)
        if not isinstance(binding, Mapping) or regulation.get(field) != binding.get("approvedValue"):
            continue  # Independently entered planning inputs keep their existing behavior.
        basis = binding.get("planningBasis") or {}
        reason = _planning_block(basis, project.get("land") or {})
        evidence[field_key] = {
            "status": "site_recheck_required" if reason else "applied",
            "reason": reason, "value": binding["approvedValue"], "unit": binding.get("unit"),
            "snapshotId": binding.get("snapshotId"), "documentVersionId": binding.get("documentVersionId"),
            "sourceLocator": binding.get("sourceLocator"), "planningBasis": basis,
        }
        if reason:
            regulation.pop(field, None)
    return regulation, evidence


class ParserInputApplicationUnavailable(RuntimeError):
    pass


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _approved_items(store: ParserV2RecordStore, tenant_id: str, project_id: str, snapshot_id: str) -> tuple[dict, list[dict]]:
    record = next((row for row in store.list_approved_input_snapshots(tenant_id, project_id, active_only=True)
                   if row.get("snapshotId") == snapshot_id), None)
    if record is None:
        raise ParserV2ApprovalError("approved snapshot is absent or invalidated")
    snapshot = approved_input_snapshot_wire_payload(record)
    if snapshot.get("approvalStatus") != "approved" or snapshot.get("fieldRegistryVersion") != FIELD_REGISTRY_VERSION:
        raise ParserV2ApprovalError("snapshot approval or field registry is no longer current")
    selections = {row["selectionId"]: row for row in store.list_canonical_selections(tenant_id, project_id, active_only=True)}
    candidates = {row["candidateId"]: row for row in store.list_candidates(tenant_id, project_id)}
    runs = {row["parsingRunId"]: row for row in store.list_parsing_runs(tenant_id, project_id)}
    versions = {row["documentVersionId"]: row for row in store.list_document_versions(tenant_id, project_id)}
    reviews = store.list_review_decisions(tenant_id, project_id)
    conflicts = store.list_source_conflicts(tenant_id, project_id)
    items = []
    for item in snapshot.get("inputItems") or []:
        if item.get("fieldKey") not in TARGETS or item.get("entityId") is not None:
            continue
        selection = selections.get(item["selectionId"])
        if not selection or selection.get("candidateId") != item["candidateId"] or selection.get("reviewDecisionId") != item["reviewDecisionId"]:
            raise ParserV2ApprovalError("snapshot canonical selection is no longer active")
        candidate = candidates.get(item["candidateId"])
        if candidate is None:
            raise ParserV2ApprovalError("approved candidate is no longer available")
        metadata = candidate.get("metadata") or {}
        if metadata.get("referenceOnly") or metadata.get("noFuturePfProjection") or "FACT_BASIS_REQUIRED" in (candidate.get("validationCodes") or []):
            raise ParserV2ApprovalError("reference-only candidates cannot be applied as project inputs")
        decisions = [row for row in reviews if row.get("candidateId") == item["candidateId"]]
        if not decisions or decisions[-1].get("reviewDecisionId") != item["reviewDecisionId"] or decisions[-1].get("action") != "approve":
            raise ParserV2ApprovalError("snapshot does not reference the latest approved review")
        run = runs.get(item["parsingRunId"], {})
        if run.get("executionStatus") not in {"completed", "completed_with_warnings"}:
            raise ParserV2ApprovalError("snapshot parsing run is not successfully completed")
        version = versions.get(item["documentVersionId"], {})
        for key in ("sourceHash", "sha256"):
            if item.get(key) != candidate.get(key) or item.get(key) != version.get(key):
                raise ParserV2ApprovalError("snapshot source version/hash changed")
        if item.get("normalizedValue") != candidate.get("normalizedValue") or item.get("unit") != candidate.get("unit"):
            raise ParserV2ApprovalError("snapshot value/unit no longer matches its candidate")
        issues = validate_candidate_against_registry(
            ontology_version=str(candidate.get("ontologyVersion") or ""), field_key=item["fieldKey"],
            normalized_value=item.get("normalizedValue"), unit=item.get("unit"), entity_id=None,
            evidence=candidate.get("evidence") or [], presence_status=str(candidate.get("presenceStatus") or ""),
            origin_type=str(candidate.get("originType") or ""), metadata=metadata,
        )
        if any(issue.blocking for issue in issues):
            raise ParserV2ApprovalError("approved input fails current governed field validation")
        if any(row.get("conflictStatus") == "open" and item["candidateId"] in row.get("candidateIds", [])
               for row in conflicts):
            raise ParserV2ApprovalError("approved input has an unresolved source conflict")
        approved = deepcopy(item)
        if item["fieldKey"] in PLANNING_FIELDS:
            approved["planningBasis"] = {key: deepcopy(metadata[key]) for key in _PLANNING_BASIS_KEYS if key in metadata}
        items.append(approved)
    if not items:
        raise ParserV2ApprovalError("snapshot has no supported project-level identity, site or planning input")
    return snapshot, items


def build_parser_input_application_preview(*, store: ParserV2RecordStore, tenant_id: str, project_id: str,
                                         snapshot_id: str, project: Mapping[str, Any]) -> dict:
    snapshot, inputs = _approved_items(store, tenant_id, project_id, snapshot_id)
    version = (project.get("_meta") or {}).get("stateVersion")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise ParserInputApplicationUnavailable("versioned project authority is required")
    items = []
    for item in inputs:
        group, key = TARGETS[item["fieldKey"]]
        current = (project.get(group) or {}).get(key)
        view = {"fieldKey": item["fieldKey"], "targetPath": ".".join((group, key)),
                "currentValue": deepcopy(current), "approvedValue": item.get("normalizedValue"),
                "unit": item.get("unit"), "selectionId": item["selectionId"], "candidateId": item["candidateId"],
                "documentVersionId": item["documentVersionId"], "sourceHash": item["sourceHash"],
                "sourceLocator": item["sourceLocator"], "changed": current != item.get("normalizedValue")}
        if item["fieldKey"] in PLANNING_FIELDS:
            basis = item["planningBasis"]
            view.update(planningBasis=basis, blockedReason=_planning_block(basis, project.get("land") or {}))
        items.append(view)
    result = {"schemaVersion": SCHEMA, "projectId": project_id, "snapshotId": snapshot_id,
              "snapshotHash": _digest(snapshot), "expectedStateVersion": version, "items": items,
              "lastApplication": deepcopy(project.get("parserInputApplication")),
              "limitations": ["선택한 사업 기본 입력과 사업지가 확인된 계획 수치를 반영합니다. 법정 기준과 인허가·재무 승인은 해당 검토 경로에서 별도로 확인합니다."]}
    result["previewHash"] = _digest(result)
    return result


def apply_parser_approved_inputs(*, tenant_id: str, project_id: str, snapshot_id: str, actor_id: str,
                                application_id: str, field_keys: list[str], expected_snapshot_hash: str,
                                expected_state_version: int, expected_preview_hash: str,
                                transaction_pair: Callable | None = None) -> dict:
    if not field_keys or len(set(field_keys)) != len(field_keys) or set(field_keys) - TARGETS.keys():
        raise ValueError("select supported input fields without duplicates")
    with (transaction_pair or _runtime_transaction_pair)(tenant_id, project_id) as (store, repository):
        project = repository.get(project_id)
        if not project:
            raise LookupError("Project not found")
        preview = build_parser_input_application_preview(store=store, tenant_id=tenant_id, project_id=project_id,
                                                        snapshot_id=snapshot_id, project=project)
        if preview["snapshotHash"] != expected_snapshot_hash:
            raise ParserV2ApprovalError("approved snapshot hash changed")
        by_key = {item["fieldKey"]: item for item in preview["items"]}
        if set(field_keys) - by_key.keys():
            raise ParserV2ApprovalError("snapshot does not contain every selected input")
        request_hash = _digest({"applicationId": application_id, "snapshotId": snapshot_id,
                                "snapshotHash": expected_snapshot_hash, "fieldKeys": sorted(field_keys),
                                "expectedStateVersion": expected_state_version, "expectedPreviewHash": expected_preview_hash,
                                "actorId": actor_id})
        previous = project.get("parserInputApplication") or {}
        if previous.get("applicationId") == application_id:
            if previous.get("requestHash") != request_hash:
                raise ParserV2ApprovalError("application identity reused with different content")
            if any(by_key[key]["currentValue"] != by_key[key]["approvedValue"] for key in field_keys):
                raise ParserV2ApprovalError("previously applied inputs have since changed")
            return {"applicationId": application_id, "status": "already_applied", "appliedFieldKeys": sorted(field_keys)}
        if preview["expectedStateVersion"] != expected_state_version or preview["previewHash"] != expected_preview_hash:
            raise ParserV2ApprovalError("project inputs changed after preview")
        if PLANNING_FIELDS.intersection(field_keys):
            land = dict(project.get("land") or {})
            if "land.address" in field_keys and _address_key(by_key["land.address"]["approvedValue"]) != _address_key(land.get("address")):
                # Verify the new site before applying numbers from that site.
                raise ParserV2ApprovalError("apply the changed project address before applying planning ratios")
            if "land.area_sqm" in field_keys:
                land["area_sqm"] = by_key["land.area_sqm"]["approvedValue"]
            for field_key in PLANNING_FIELDS.intersection(field_keys):
                item = by_key[field_key]
                if item["blockedReason"] or _planning_block(item["planningBasis"], land):
                    raise ParserV2ApprovalError(item["blockedReason"] or "selected area and planning ratio use different site bases")
        # Build the complete next envelope, preserving unselected field bindings
        # while replacing each selected binding as a whole immutable source row.
        # The project repository replaces this top-level envelope, not its leaves.
        bindings = project.get("parserApprovedInputBindings") or {}
        if not isinstance(bindings, Mapping):
            raise ParserV2ApprovalError("existing approved input bindings are malformed")
        patch: dict[str, Any] = {"parserApprovedInputBindings": deepcopy(dict(bindings))}
        for field_key in field_keys:
            item = by_key[field_key]
            group, key = TARGETS[field_key]
            patch.setdefault(group, {})[key] = deepcopy(item["approvedValue"])
            patch["parserApprovedInputBindings"][field_key] = {
                **deepcopy(item), "snapshotId": snapshot_id, "snapshotHash": expected_snapshot_hash,
                "applicationId": application_id, "appliedBy": actor_id,
            }
        patch["parserInputApplication"] = {"applicationId": application_id, "requestHash": request_hash,
            "snapshotId": snapshot_id, "snapshotHash": expected_snapshot_hash, "fieldKeys": sorted(field_keys),
            "appliedBy": actor_id, "appliedAt": datetime.now(timezone.utc).isoformat()}
        updated = repository.update(project_id, patch, expected_state_version=expected_state_version)
        if updated is None:
            raise LookupError("Project was deleted before approved inputs could be applied")
        return {"applicationId": application_id, "status": "applied", "appliedFieldKeys": sorted(field_keys)}


@contextmanager
def _runtime_transaction_pair(tenant_id: str, project_id: str):
    from db.repositories.request_project_repository import current_project_scope
    from db.repositories.parser_v2_repository import ParserV2PostgresRepository
    from db.repositories.postgres_project_repository import PostgresProjectRepository
    from db.postgres_runtime_pool import api_tenant_transaction
    scope = current_project_scope()
    if scope is None or scope.tenant_id != tenant_id:
        raise ParserInputApplicationUnavailable("normalized verified project authority is required")
    with (scope.transaction_factory or api_tenant_transaction)(tenant_id) as connection:
        session = ParserV2PostgresRepository().bind(connection, tenant_id, project_id)

        def records(_project_id: str, *, record_type: str, limit: int = 1000):
            return session.list_records(record_type, limit=limit)

        def readonly(*_args, **_kwargs):
            raise RuntimeError("input application may not mutate Parser V2 records")

        @contextmanager
        def same_connection(_tenant_id: str):
            if _tenant_id != tenant_id:
                raise ValueError("transaction tenant mismatch")
            yield connection

        store = ParserV2RecordStore(upsert_fn=readonly, list_fn=records)
        repository = PostgresProjectRepository(tenant_id=tenant_id, transaction_factory=same_connection)
        yield store, repository

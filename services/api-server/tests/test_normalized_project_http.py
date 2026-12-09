"""Exercise real HTTP routes with no project in the compatibility dictionary.

DB transport and the parser are injected; calculation, request scope and atomic
storage run unchanged. Restricted PostgreSQL/RLS is checked in the live suite.
"""
from contextlib import contextmanager
from copy import deepcopy
from fastapi import HTTPException
from fastapi.testclient import TestClient
import main
import storage
from routers import projects
from db import postgres
from db.repositories import calculation_run_repository
from db.repositories import deal_state_repository
from test_request_project_scope import Authority
from test_normalized_calculation_writes import Connection
from test_cash_flow_dependencies import request_data


def test_upload_calculate_get_without_compatibility_project(monkeypatch):
    authority = Authority('tenant-a')
    original_update = authority.update
    def update(key, data, expected_state_version=None):
        return original_update(key, {**deepcopy(authority.row), **data}, expected_state_version)
    authority.update = update
    for module in (main, projects, storage):
        monkeypatch.setattr(module, 'storage_backend', lambda: 'postgres')
    monkeypatch.setattr(projects, 'PROJECTS_DB', {})
    monkeypatch.setattr(projects, 'PostgresProjectRepository', lambda **kw: authority)
    identity = lambda *_args, **_kw: {'user': {'tenantId':'tenant-a', 'userId':'reviewer'}}
    for module in (main, projects):
        monkeypatch.setattr(module, 'identity_context_from_request', identity)
        monkeypatch.setattr(module, 'enforce_project_tenant_scope', lambda *_: None)
    monkeypatch.setattr(projects, 'authorize_request', lambda *_: None)
    monkeypatch.setattr(projects, 'ai_context_from_request', lambda *_args, **_kw: {})
    monkeypatch.setattr(main, 'record_user_activity_log', lambda row: row)
    class Activity:
        def append_api_request(self, event):
            return event['eventId']
    monkeypatch.setattr(main, 'normalized_activity_repository', lambda **kw: Activity())
    async def parse(pid, file, context):
        assert await file.read() == b'uploaded evidence'
        return {'source_documents':[{'archiveId':'source-1','documentType':'business_plan'}],
                'feasibility_input':{'total_revenue':200, 'total_cost':80}}
    monkeypatch.setattr(projects, 'parse_uploaded_business_plan', parse)
    monkeypatch.setattr(projects, '_maybe_auto_reanalyze_on_upload', lambda *_: None)
    monkeypatch.setattr(storage, '_load_json_state', lambda: (_ for _ in ()).throw(AssertionError('JSON authority used')))
    connections=[]
    @contextmanager
    def transaction(tenant):
        assert tenant == 'tenant-a'
        conn=Connection()
        connections.append(conn)
        yield conn
    repository = calculation_run_repository.PostgresCalculationRunRepository
    monkeypatch.setattr(calculation_run_repository, 'PostgresCalculationRunRepository',
        lambda **kw: repository(**{**kw, 'transaction_factory':transaction}))
    client=TestClient(main.app)
    uploaded=client.post('/projects/p/upload', files={'file':('plan.txt',b'uploaded evidence','text/plain')})
    assert uploaded.status_code == 200, uploaded.text
    calculated=client.post('/projects/p/cash-flow/run', json=request_data())
    assert calculated.status_code == 200, calculated.text
    assert calculated.json()['dependentExecutionStatus'] == 'completed'
    assert calculated.json()['summary']['totalRevenue'] == 200
    reloaded=client.get('/projects/p')
    assert reloaded.status_code == 200
    assert reloaded.json()['source_documents'][0]['archiveId'] == 'source-1'
    assert reloaded.json()['_meta']['stateVersion'] == 2
    assert len(connections) == 5
    assert all(conn.writes[:2] == ['run','outbox'] for conn in connections)
    assert projects.PROJECTS_DB == {}


def test_workspace_context_reads_normalized_data_without_compatibility_state(monkeypatch):
    authority = Authority("tenant-a")
    authority.row.update({
        "project": {"id": "p", "name": "Saved project"},
        "source_documents": [{"archiveId": "doc-1", "documentType": "business_plan"}],
        "landLedger": {"parcels": [{"pnu": "1111010100100010000"}]},
    })
    original_project = deepcopy(authority.row)
    for module in (main, projects, storage):
        monkeypatch.setattr(module, "storage_backend", lambda: "postgres")
    monkeypatch.setattr(projects, "PostgresProjectRepository", lambda **kw: authority)
    identity = lambda *_args, **_kw: {"user": {"tenantId": "tenant-a", "userId": "reviewer"}}
    for module in (main, projects):
        monkeypatch.setattr(module, "identity_context_from_request", identity)
        monkeypatch.setattr(module, "enforce_project_tenant_scope", lambda *_: None)

    def forbid_legacy(*_args, **_kw):
        raise AssertionError("A normalized workspace read used legacy state")

    monkeypatch.setattr(storage, "_load_json_state", forbid_legacy)
    monkeypatch.setattr(projects, "_persist_shared_deal_state_graph", forbid_legacy)
    monkeypatch.setattr(projects, "record_user_activity_log", forbid_legacy)
    calls = []

    def authorize(_request, permission):
        assert permission == "project:read"
        if _request.headers.get("x-test-deny") == "true":
            raise HTTPException(status_code=403, detail="denied")

    class DealState:
        def __init__(self, *, tenant_id, **_kw):
            assert tenant_id == "tenant-a"

        def list_records(self, project_id, *, record_type, **_kw):
            calls.append("facts")
            assert (project_id, record_type) == ("p", "parsed_fact")
            return [{"recordId": "fact-1", "recordType": "parsed_fact", "domain": "land"}]

    def list_artifacts(table, *, where, limit):
        calls.append("artifacts")
        assert (table, where, limit) == ("chief_pod_artifacts", {"project_id": "p"}, 100)
        return []

    class Activity:
        def append_api_request(self, event):
            return event["eventId"]

    monkeypatch.setattr(projects, "authorize_request", authorize)
    monkeypatch.setattr(deal_state_repository, "PostgresDealStateRepository", DealState)
    monkeypatch.setattr(postgres, "list_typed_jsonb_records", list_artifacts)
    monkeypatch.setattr(main, "normalized_activity_repository", lambda **_kw: Activity())
    client = TestClient(main.app)
    route = "/projects/p/workspace/context?page=input_package"
    assert client.get(route, headers={"x-test-deny": "true"}).status_code == 403
    assert client.get("/projects/outside/workspace/context").status_code == 404
    assert calls == []

    response = client.get(route)
    assert response.status_code == 200, response.text
    context = response.json()
    assert context["contextCompleteness"] == "partial"
    assert context["projectMemory"]["projectName"] == "Saved project"
    assert context["projectMemory"]["sourceDocumentCount"] == 1
    assert context["pageData"]["sourceDocuments"][0]["archiveId"] == "doc-1"
    assert context["pageData"]["parsedFactCount"] == 1
    assert context["pageData"]["landLedgerSummary"]["pnuCount"] == 1
    assert "landEvidenceSummary" not in context["pageData"]
    assert "missingInputRegister" not in context["pageData"]
    assert "dealStateGraph" not in context
    assert calls == ["facts", "artifacts"]
    assert authority.row == original_project

    monkeypatch.setattr(projects, "PostgresLegalReviewProjectionRepository", forbid_legacy)
    monkeypatch.setattr(projects, "list_land_evidence_records", lambda project_id: [])
    land = client.get("/projects/p/workspace/context?page=land").json()
    assert land["pageData"]["landLedger"]["parcels"][0]["pnu"] == "1111010100100010000"
    assert "landLegalReview" not in land["pageData"]
    assert land["pageData"]["landEvidenceRecords"] == []
    assert "landEvidence" not in land["unavailableSections"]

    def unavailable(_project_id):
        raise OSError("unavailable")

    monkeypatch.setattr(projects, "list_land_evidence_records", unavailable)
    degraded = client.get("/projects/p/workspace/context?page=land")
    assert degraded.status_code == 200
    assert degraded.json()["pageData"]["landLedger"] == land["pageData"]["landLedger"]
    assert "landEvidence" in degraded.json()["unavailableSections"]


def test_normalized_document_review_keeps_archives_and_runs_without_legacy_glossary(monkeypatch):
    from core import authz
    from use_cases.parser_v2_records import (
        DOCUMENT_VERSION_RECORD_TYPE,
        PARSED_FACT_CANDIDATE_RECORD_TYPE,
        PARSING_RUN_RECORD_TYPE,
    )

    authority = Authority("tenant-a")
    records = {kind: [] for kind in (
        DOCUMENT_VERSION_RECORD_TYPE, PARSING_RUN_RECORD_TYPE, PARSED_FACT_CANDIDATE_RECORD_TYPE,
    )}
    source_documents = []
    for index in range(1, 5):
        archive_id = str(index) * 64
        document_version_id = f"version-{index}"
        run_id = f"run-{index}"
        source_documents.append({
            "archiveId": archive_id,
            "originalFileName": f"plan-{index}.pdf",
            "downloadUrl": f"/projects/p/source-documents/{archive_id}/download",
        })
        scope = {"projectId": "p", "tenantId": "tenant-a", "documentVersionId": document_version_id}
        records[DOCUMENT_VERSION_RECORD_TYPE].append({
            **scope, "recordType": DOCUMENT_VERSION_RECORD_TYPE, "archiveId": archive_id,
        })
        records[PARSING_RUN_RECORD_TYPE].append({
            **scope, "recordType": PARSING_RUN_RECORD_TYPE,
            "parsingRunId": run_id, "executionStatus": "completed",
        })
        records[PARSED_FACT_CANDIDATE_RECORD_TYPE].append({
            **scope, "recordType": PARSED_FACT_CANDIDATE_RECORD_TYPE,
            "parsingRunId": run_id, "candidateId": f"candidate-{index}",
            "fieldKey": "cost.total_project_cost", "validationStatus": "passed",
            "reviewStatus": "pending", "authority": "submitted_document",
            "evidence": [{"evidenceId": f"evidence-{index}", "documentVersionId": document_version_id,
                          "pageNumber": 1, "rawTextSha256": archive_id}],
        })
    authority.row["source_documents"] = source_documents
    saved = deepcopy(authority.row)
    for module in (main, projects, storage):
        monkeypatch.setattr(module, "storage_backend", lambda: "postgres")
    monkeypatch.setenv("REALYTICS_RBAC_MODE", "strict")
    monkeypatch.setenv("REALYTICS_TENANT_ISOLATION_MODE", "strict")
    monkeypatch.setattr(projects, "PROJECTS_DB", {})
    monkeypatch.setattr(projects, "PostgresProjectRepository", lambda **_kw: authority)
    monkeypatch.setattr(projects, "PARSER_V2_RUNTIME_DEPENDENCIES", {})

    def identity(request):
        return {
            "authenticated": True,
            "user": {"tenantId": request.headers.get("x-test-tenant", "tenant-a"), "userId": "reviewer"},
            "permissions": [] if request.headers.get("x-test-deny") else ["evidence:read"],
        }

    for module in (authz, main, projects):
        monkeypatch.setattr(module, "identity_context_from_request", identity)

    def forbid_legacy(*_args, **_kw):
        raise AssertionError("Normalized review tried to read legacy glossary state")

    monkeypatch.setattr(storage, "_load_json_state", forbid_legacy)
    monkeypatch.setattr(projects, "list_glossary_candidates_use_case", forbid_legacy)
    calls = []
    events = []

    class DealState:
        def __init__(self, *, tenant_id, **_kw):
            assert tenant_id == "tenant-a"

        def list_records(self, project_id, *, record_type, **_kw):
            assert project_id == "p"
            calls.append(record_type)
            return records.get(record_type, [])

    class Activity:
        def append_api_request(self, event):
            return event["eventId"]

        def append_project_event(self, event_type, event):
            events.append((event_type, event["metadata"]))

    monkeypatch.setattr(deal_state_repository, "PostgresDealStateRepository", DealState)
    monkeypatch.setattr(main, "normalized_activity_repository", lambda **_kw: Activity())
    monkeypatch.setattr(projects, "PostgresActivityLogRepository", lambda **_kw: Activity())
    client = TestClient(main.app)
    route = "/projects/p/workspace/document-review"
    assert client.get(route, headers={"x-test-deny": "true"}).status_code == 403
    assert client.get(route, headers={"x-test-tenant": "tenant-b"}).status_code == 403
    assert client.get("/projects/outside/workspace/document-review").status_code == 404
    assert not calls
    assert not events

    response = client.get(route)
    assert response.status_code == 200, response.text
    result = response.json()
    assert len(result["sourceDocuments"]) == len(result["runs"]) == len(result["reviewQueue"]) == 4
    archives = {row["archiveId"]: row for row in result["sourceDocuments"]}
    for package in result["packages"]:
        version = package["documentVersion"]
        assert archives[version["archiveId"]]["downloadUrl"]
        candidate, = package["candidates"]
        assert candidate["documentVersionId"] == version["documentVersionId"]
        assert candidate["evidence"][0]["documentVersionId"] == version["documentVersionId"]
    assert result["glossaryCandidates"] == []
    assert result["warnings"] == ["DOCUMENT_GLOSSARY_UNAVAILABLE"]
    assert result["authority"]["approvalAuthority"] == "approved_input_snapshot_only"
    assert len(events) == 1
    assert events[0][0] == "document_review_workspace_loaded"
    assert events[0][1]["sourceDocumentCount"] == 4
    assert authority.row == saved


def test_normalized_map_reads_parcels_without_legacy_state_or_lookup_writes(monkeypatch):
    authority = Authority("tenant-a")
    first, second = "1111010100100010000", "1111010100100020000"
    point = {"type": "Point", "coordinates": [126.97, 37.56]}
    boundary = {"type": "Polygon", "coordinates": [[
        [126.97, 37.56], [126.98, 37.56], [126.97, 37.57], [126.97, 37.56],
    ]]}
    authority.row["land_ledger"] = {"parcels": [
        {"lotNumber": "1", "pnu": first},
        {"lotNumber": "2", "pnu": second, "geometry": point},
    ]}
    saved = deepcopy(authority.row)
    for module in (main, projects, storage):
        monkeypatch.setattr(module, "storage_backend", lambda: "postgres")
    monkeypatch.setattr(projects, "PROJECTS_DB", {})
    monkeypatch.setattr(projects, "PostgresProjectRepository", lambda **_: authority)
    monkeypatch.setattr(main, "enforce_project_tenant_scope", lambda *_: None)
    identity = {"authenticated": True, "user": {"tenantId": "tenant-a", "userId": "reviewer"}}
    for module in (main, projects):
        monkeypatch.setattr(module, "identity_context_from_request", lambda *_args, **_kwargs: identity)

    class DealState:
        def __init__(self, *, tenant_id, **_kw):
            assert tenant_id == "tenant-a"

        def list_records(self, project_id, *, record_type, **_kw):
            assert (project_id, record_type) == ("p", "land_evidence")
            return []

    class Activity:
        def append_api_request(self, event):
            return event["eventId"]

    def forbid_legacy(*_args, **_kw):
        raise AssertionError("Map reads must not touch legacy state or write project data")

    monkeypatch.setattr(storage, "_load_json_state", forbid_legacy)
    monkeypatch.setattr(projects, "attach_active_restructuring_cures", forbid_legacy)
    monkeypatch.setattr(authority, "update", forbid_legacy)
    monkeypatch.setattr(deal_state_repository, "PostgresDealStateRepository", DealState)
    monkeypatch.setattr(main, "normalized_activity_repository", lambda **_kw: Activity())
    monkeypatch.setattr(projects, "vworld_configured", lambda: False)
    looked_up = []

    def fetch(pnu, *, timeout):
        assert 0 < timeout <= 4.0
        looked_up.append(pnu)
        return boundary, {"status": "resolved"}

    monkeypatch.setattr(projects, "fetch_parcel_geometry_by_pnu", fetch)
    client = TestClient(main.app)
    route = "/projects/p/map?resolve_geometry=true&geometry_limit=1"
    response = client.get(route)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["geometryResolution"]["status"] == "not_configured"
    assert payload["summary"]["boundaryParcelCount"] == 0
    assert payload["summary"]["pointParcelCount"] == 1
    assert looked_up == []

    monkeypatch.setattr(projects, "vworld_configured", lambda: True)
    assert client.get(f"{route}&focus_pnu=1111010100100030000").json()["geometryResolution"]["attemptedCount"] == 0
    assert client.get("/projects/outside/map").status_code == 404
    response = client.get(f"{route}&focus_pnu={second}")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert looked_up == [second]
    assert payload["geometryResolution"]["status"] == "resolved"
    assert payload["summary"]["boundaryParcelCount"] == 1
    assert payload["summary"]["pointParcelCount"] == 0
    assert [row["geometry"] for row in payload["parcelGeoJson"]["features"]] == [None, boundary]
    assert authority.row == saved


def test_normalized_parcel_resolution_and_legal_run_keep_same_tenant_evidence(monkeypatch):
    from integrations import vworld
    from use_cases import legal_pod

    authority = Authority("tenant-a")
    authority.row.update({
        "project": {"id": "p", "type": "officetel"},
        "land": {"address": "경기도 용인시 기흥구 상갈동 13", "area_sqm": 1000},
        "land_ledger": {"parcels": [{"lotNumber": "13", "areaSqm": 1000}]},
    })
    original_update = authority.update

    def update(key, data, expected_state_version=None):
        return original_update(key, {**deepcopy(authority.row), **data}, expected_state_version)

    authority.update = update
    for module in (main, projects, storage, legal_pod):
        monkeypatch.setattr(module, "storage_backend", lambda: "postgres")
    monkeypatch.setattr(projects, "PROJECTS_DB", {})
    monkeypatch.setattr(projects, "PostgresProjectRepository", lambda **_kwargs: authority)
    identity = {"authenticated": True, "user": {"tenantId": "tenant-a", "userId": "reviewer"}}
    for module in (main, projects):
        monkeypatch.setattr(module, "identity_context_from_request", lambda *_args, **_kwargs: identity)
    monkeypatch.setattr(projects, "authorize_request", lambda *_args: identity)
    monkeypatch.setattr(projects, "_stored_chief_evidence_options", lambda _pid, _data, options: options)
    monkeypatch.setattr(projects, "record_sensitive_project_event", lambda *_args, **_kwargs: None)

    def forbid_compatibility(*_args, **_kwargs):
        raise AssertionError("Normalized Legal Pod touched the compatibility store")

    monkeypatch.setattr(storage, "_load_json_state", forbid_compatibility)
    monkeypatch.setattr(projects, "upsert_legal_review_record", forbid_compatibility)
    monkeypatch.setattr(legal_pod, "upsert_legal_review_record", forbid_compatibility)
    monkeypatch.setattr(legal_pod, "upsert_permit_review_record", forbid_compatibility)
    monkeypatch.setattr(projects, "postgres_configured", lambda: True)
    monkeypatch.setattr(projects, "PostgresLegalTenantOverlayRepository", lambda **_kwargs: object())
    monkeypatch.setattr(legal_pod, "resolve_project_legal_context", lambda *_args, **_kwargs: {
        "lawContext": {"connected": False, "references": []},
        "legalIntelligence": {"evidenceStatus": "unverified", "references": []},
    })

    pnu = "4146310300100130000"
    monkeypatch.setattr(vworld, "resolve_legal_dong_code", lambda _addr, **_kwargs: pnu[:10])
    monkeypatch.setattr(vworld, "fetch_parcel_by_pnu", lambda value, **_kwargs: (
        {"pnu": value, "jibun": "13", "jiga": "1500000"}, {"status": "resolved"},
    ))
    deal_rows = {}

    class DealState:
        def __init__(self, *, tenant_id, **_kwargs):
            assert tenant_id == "tenant-a"

        def list_records(self, project_id, *, record_type=None, **_kwargs):
            assert project_id == "p"
            return [row for row in deal_rows.values() if record_type in (None, row["recordType"])]

        def upsert_records(self, project_id, rows):
            assert project_id == "p"
            for row in rows:
                assert row["tenantId"] == "tenant-a"
                deal_rows[row["recordId"]] = row
            return rows

    class Activity:
        def append_api_request(self, event):
            return event["eventId"]

    captured = {}

    class Projection:
        def __init__(self, *, tenant_id, project_id):
            assert (tenant_id, project_id) == ("tenant-a", "p")

        def append_legal_pod_run(self, *, legal, permit, actor_id):
            assert actor_id == "reviewer"
            assert permit.analysis_only
            captured["legal"] = legal
            return {
                "legalReview": {"reviewVersionId": "legal-1", "reviewVersion": 1, "projectionSha256": "sha256:" + "a" * 64},
                "permitReview": {"reviewVersionId": "permit-1", "reviewVersion": 1, "projectionSha256": "sha256:" + "b" * 64},
            }

    monkeypatch.setattr(deal_state_repository, "PostgresDealStateRepository", DealState)
    monkeypatch.setattr(main, "normalized_activity_repository", lambda **_kwargs: Activity())
    monkeypatch.setattr(projects, "PostgresLegalReviewProjectionRepository", Projection)
    client = TestClient(main.app)


    revision = projects.parcel_preview_batch("p", authority.row, {}).revision
    preview_map_payload = {"parcelIndex": 1, "parcelRevision": revision, "pnu": pnu}
    map_calls = []
    geometry = {"type": "Polygon", "coordinates": [[[127.1, 37.1], [127.2, 37.1], [127.1, 37.2], [127.1, 37.1]]]}
    monkeypatch.setattr(projects, "vworld_configured", lambda: True)

    def fetch_geometry(value, **_kwargs):
        map_calls.append(value)
        return geometry, {"status": "resolved"}

    monkeypatch.setattr(projects, "fetch_parcel_geometry_by_pnu", fetch_geometry)
    map_url = "/projects/p/legal-pod/preview-map"
    before_map = deepcopy(authority.row)
    assert client.post(map_url, json={**preview_map_payload, "parcelRevision": "a" * 64}).status_code == 409
    assert client.post(map_url, json={**preview_map_payload, "pnu": "4146310300100140000"}).status_code == 409
    assert not map_calls
    mapped = client.post(map_url, json=preview_map_payload)
    assert mapped.status_code == 200, mapped.text
    assert mapped.headers["Cache-Control"] == "private, no-store"
    features = mapped.json()["parcelGeoJson"]["features"]
    assert len(features) == 1 and features[0]["properties"]["pnu"] == pnu
    assert features[0]["geometry"] == geometry
    assert mapped.json()["parcelBoundary"] == {"status": "confirmed", "pnu": pnu, "provider": "VWorld"}
    assert map_calls == [pnu]

    for provider_status, expected_status in (("error", "provider_unavailable"), ("missing", "boundary_unconfirmed")):
        monkeypatch.setattr(projects, "fetch_parcel_geometry_by_pnu", lambda _pnu, **_kwargs: (None, {"status": provider_status}))
        unavailable = client.post(map_url, json=preview_map_payload)
        assert unavailable.status_code == 200, unavailable.text
        assert unavailable.headers["Cache-Control"] == "private, no-store"
        payload = unavailable.json()
        assert payload["parcelBoundary"] == {"status": expected_status, "pnu": pnu, "provider": "VWorld"}
        assert payload["summary"]["boundaryParcelCount"] == 0
        assert payload["center"] is None
        assert payload["parcelGeoJson"]["features"][0]["geometry"] is None

    assert authority.row == before_map
    assert not deal_rows

    resolved = client.post("/projects/p/land/parcels/resolve")
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["results"][0]["pnu"] == pnu
    assert authority.row["land_ledger"]["parcels"][0]["pnu"] == pnu
    evidence = deal_rows[f"land_evidence:pnu_resolution:{pnu}"]["landEvidenceRecord"]
    assert evidence["verificationStatus"] == "resolved"

    stored_inputs = deepcopy(authority.row)
    before_preview = deepcopy(deal_rows)
    preview = client.post("/projects/p/legal-pod/preview")
    assert preview.status_code == 200, preview.text
    assert "no-store" in preview.headers["Cache-Control"]
    preview_body = preview.json()
    assert preview_body["previewOnly"] is True
    batch = preview_body["parcelBatch"]
    assert batch["totalParcels"] == 1 and batch["nextOffset"] is None
    assert batch["rows"][0]["pnu"] == pnu and batch["rows"][0]["status"] == "confirmed"
    assert client.post("/projects/p/legal-pod/preview", json={
        "parcelRevision": "a" * 64, "parcelIndexes": [1],
    }).status_code == 409
    retry = client.post("/projects/p/legal-pod/preview", json={
        "parcelRevision": batch["parcelRevision"], "parcelIndexes": [1],
    })
    assert retry.status_code == 200 and retry.json()["previewHash"] == preview_body["previewHash"]
    assert preview_body["legalReview"]["developabilityAnalysis"]["heightReview"]["parcelReviews"][0]["pnu"] == pnu
    assert not captured
    assert deal_rows == before_preview
    assert authority.row == stored_inputs

    summary_url = "/projects/p/legal-pod/preview-summary"
    summary_request = {"sections": ["permit"], "expectedPreviewHash": "a" * 64}
    assert client.post(summary_url, json=summary_request).status_code == 409
    assert deal_rows == before_preview
    summary_request["expectedPreviewHash"] = preview_body["previewHash"]
    saved = client.post(summary_url, json=summary_request)
    assert saved.status_code == 200, saved.text
    row = saved.json()
    assert row["reportEligible"] is False
    assert set(row["summary"]) == {"permit"}
    assert row["summary"]["permit"]["useClassification"] == "officetel"
    assert deal_rows == before_preview
    assert authority.row["landLegalPreviewSummaries"] == [row]
    stored_summary_state = deepcopy(authority.row)
    assert client.post(summary_url, json=summary_request).json()["recordId"] == row["recordId"]
    assert authority.row == stored_summary_state
    assert client.get(summary_url).json()["items"][0]["recordId"] == row["recordId"]
    assert authority.row["land_ledger"] == stored_inputs["land_ledger"]
    assert not captured

    response = client.post("/projects/p/legal-pod/run", json={"autoEnrichLand": False})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["normalizedProjectionPersistence"]["persisted"] is True
    parcels = result["legalReview"]["parcelLegalReviews"]
    assert parcels[0]["pnu"] == pnu
    assert sorted(parcels[0]["evidenceIds"]) == sorted([f"pnu_resolution:{pnu}", f"official_land_price:{pnu}"])
    assert captured["legal"].display["parcelLegalReviews"] == parcels
    assert authority.row["legalReview"]["reviewId"] == result["legalReview"]["reviewId"]
    assert projects.PROJECTS_DB == {}

    # Manual codes are resolved independently of the project's uploaded ledger.
    from use_cases import land_legal_preview

    manual_pnu = "2717010400101230004"
    unverified_pnu = "2717010400101240000"
    mismatched_address_pnu = "2717010400101250000"
    eum_pnu = "2717010400101260000"
    eum_address = "대구광역시 서구 내당동 126"
    eum_url = f"https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?pnu={eum_pnu}"
    address = "대구광역시 서구 내당동 123-4"
    manual_calls = []

    def lookup_manual(value, **_kwargs):
        manual_calls.append(value)
        if value == manual_pnu:
            return {"pnu": value, "addr": address, "jibun": "123-4"}, {"status": "resolved"}
        if value == mismatched_address_pnu:
            return {"pnu": value, "addr": address, "jibun": "125"}, {"status": "resolved"}
        if value == eum_pnu:
            return None, {"status": "error"}
        return {"pnu": manual_pnu, "addr": address, "jibun": "123-4"}, {"status": "resolved"}

    def lookup_public_identity(value, **_kwargs):
        assert value == eum_pnu
        return {"pnu": value, "lotNumber": "126", "address": eum_address, "sourceUrl": eum_url}

    monkeypatch.setattr(land_legal_preview, "fetch_parcel_by_pnu", lookup_manual)
    monkeypatch.setattr(land_legal_preview, "fetch_parcel_identity_preview", lookup_public_identity)
    monkeypatch.setattr(projects, "is_hardened_environment", lambda: True)
    monkeypatch.setattr(land_legal_preview.LandDataConnectorRouter, "lookup_parcel_address", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(legal_pod.LandDataConnectorRouter, "fetch_records_for_parcels", lambda *_args, **_kwargs: {})
    manual_payload = {"pnus": [manual_pnu, unverified_pnu, mismatched_address_pnu, eum_pnu]}
    preview_url = "/projects/p/legal-pod/preview"
    assert client.post(preview_url, json={"pnus": [manual_pnu, manual_pnu]}).status_code == 400
    assert client.post(preview_url, json={**manual_payload, "parcelOffset": 0}).status_code == 400
    assert not manual_calls

    state_before_manual = deepcopy(authority.row)
    deal_state_before_manual = deepcopy(deal_rows)
    manual_preview = client.post(preview_url, json=manual_payload)
    assert manual_preview.status_code == 200, manual_preview.text
    assert manual_preview.headers["Cache-Control"] == "private, no-store"
    assert manual_preview.json()["previewOnly"] is True
    manual_batch = manual_preview.json()["parcelBatch"]
    assert manual_batch["source"] == "manual_pnu"
    assert manual_batch["totalParcels"] == 4 and manual_batch["nextOffset"] is None
    good, rejected, bad_address, public = manual_batch["rows"]
    assert good["requestedPnu"] == good["pnu"] == manual_pnu
    assert good["status"] == "confirmed"
    assert good["address"] == address and good["parcelLabel"] == "123-4"
    assert good["sourceLocators"][0]["apiRowId"] == manual_pnu
    assert rejected["requestedPnu"] == unverified_pnu and rejected["pnu"] is None
    assert rejected["status"] == "failed" and rejected["reason"] == "manual_pnu_mismatch"
    assert bad_address["status"] == "failed" and bad_address["reason"] == "manual_pnu_address_mismatch"
    assert public["status"] == "confirmed" and public["pnu"] == eum_pnu
    assert public["address"] == eum_address and public["pnuEvidenceScope"] == "address_identity"
    assert public["sourceLocators"][0]["sourceUrl"] == eum_url
    assert public["landUseStatus"] == "not_queried"
    assert manual_batch["jurisdictions"][0]["jurisdictionName"] == "대구광역시"

    manual_map = {**manual_payload, "pnu": manual_pnu, "parcelIndex": 1, "parcelRevision": manual_batch["parcelRevision"]}
    assert client.post(map_url, json={**manual_map, "pnu": pnu}).status_code == 409
    assert client.post(map_url, json={**manual_map, "pnu": unverified_pnu, "parcelIndex": 2}).status_code == 409
    map_response = client.post(map_url, json=manual_map)
    assert map_response.status_code == 200, map_response.text
    assert map_response.json()["parcelGeoJson"]["features"][0]["properties"]["pnu"] == manual_pnu
    public_map = client.post(map_url, json={**manual_map, "pnu": eum_pnu, "parcelIndex": 4})
    assert public_map.status_code == 200, public_map.text
    assert public_map.json()["parcelBoundary"]["pnu"] == eum_pnu
    assert authority.row == state_before_manual and deal_rows == deal_state_before_manual

    save_manual = {
        **manual_payload, "sections": ["parcels"], "parcelIndexes": [1],
        "parcelRevision": manual_batch["parcelRevision"], "expectedPreviewHash": manual_preview.json()["previewHash"],
    }
    assert client.post(summary_url, json={**save_manual, "parcelIndexes": [2]}).status_code == 400
    assert client.post(summary_url, json={**save_manual, "pnus": list(reversed(manual_payload["pnus"]))}).status_code == 409
    manual_save_response = client.post(summary_url, json=save_manual)
    assert manual_save_response.status_code == 200, manual_save_response.text
    manual_saved = manual_save_response.json()
    assert manual_saved["reportEligible"] is False
    assert [item["pnu"] for item in manual_saved["summary"]["parcels"]] == [manual_pnu]
    assert authority.row["land_ledger"] == state_before_manual["land_ledger"]
    assert deal_rows == deal_state_before_manual

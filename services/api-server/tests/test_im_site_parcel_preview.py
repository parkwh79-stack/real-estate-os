from copy import deepcopy

import fitz
import pytest

from integrations import vworld
from integrations.land_data_connectors import LandDataConnectorRouter
from use_cases import intake_finalize, legal_pod
from use_cases.address_mining import mine_addresses_from_text
from use_cases.land_legal_preview import parcel_preview_batch, with_mined_representative_address
from use_cases.parcel_pnu_resolution import canonical_project_parcel_rows, resolve_parcel_rows


ADDRESS = "서울중랑구상봉동123-45번지 외 2필지"
CANONICAL_ADDRESS = "서울 중랑구 상봉동 123-45"
CADASTRAL_ADDRESS = "서울특별시 중랑구 상봉동 123-45"
DONG_CODE = "1126010200"
PNU = DONG_CODE + "101230045"
LOCATOR = {"sourceType": "document_page", "sourceDocumentId": "synthetic-im", "pageNumber": 1}


@pytest.mark.parametrize("hyphen", ["‐", "‑", "–", "−"])
def test_text_lot_hyphens_are_normalized_as_the_same_sub_lot(hyphen):
    candidate = mine_addresses_from_text(ADDRESS.replace("-", hyphen))
    assert [row["address"] for row in candidate] == [CANONICAL_ADDRESS]
    assert hyphen in candidate[0]["excerpt"]


def im_pdf(address=ADDRESS):
    with fitz.open() as doc:
        doc.new_page().insert_text((30, 40), "IM", fontname="korea")
        doc.new_page().insert_text((30, 40), f"사업 위치: {address}", fontname="korea")
        return doc.tobytes()


@pytest.fixture
def project():
    with fitz.open(stream=im_pdf(), filetype="pdf") as doc:
        extracted = doc[1].get_text()
    assert [hit["address"] for hit in mine_addresses_from_text(extracted)] == [CANONICAL_ADDRESS]
    return {
        "project": {"id": "synthetic-im", "type": "mixed_use"},
        "land": {"address": ADDRESS},
        "parserApprovedInputBindings": {"land.address": {"approvedValue": ADDRESS, "sourceLocator": LOCATOR}},
    }


def setup_public_preview(monkeypatch, response):
    monkeypatch.setattr(legal_pod, "vworld_configured", lambda: True)
    monkeypatch.setattr(vworld, "resolve_legal_dong_code", lambda *a, **kw: DONG_CODE)
    monkeypatch.setattr(vworld, "fetch_parcel_by_pnu", lambda requested, **kw: (
        {**response}, {"status": "resolved", "pnu": requested},
    ))
    monkeypatch.setattr(legal_pod, "list_land_evidence_records", lambda project_id: [])
    monkeypatch.setattr(legal_pod, "list_deal_state_records", lambda project_id: [])
    monkeypatch.setattr(legal_pod, "resolve_project_legal_context", lambda *a, **kw: {
        "lawContext": {"connected": False, "references": []},
        "legalIntelligence": {"references": []},
    })

    def evidence(self, parcels, **options):
        assert [row["pnu"] for row in parcels] == [PNU]
        return {"landUsePlanningRecords": [{
            "pnu": PNU, "sourcePnuVerified": True, "zoning": "제2종일반주거지역",
            "sourceUrlOrEvidenceId": "synthetic:official-land-use",
        }]}

    def reject_write(*args, **kwargs):
        pytest.fail("Representative-address preview must never persist")

    monkeypatch.setattr(LandDataConnectorRouter, "fetch_records_for_parcels", evidence)
    monkeypatch.setattr(legal_pod, "upsert_land_evidence_record", reject_write)
    monkeypatch.setattr(legal_pod, "upsert_legal_review_record", reject_write)


def test_representative_im_site_reaches_legal_preview_without_creating_a_ledger(project, monkeypatch):
    setup_public_preview(monkeypatch, {"pnu": PNU, "jibun": "123-45", "addr": CADASTRAL_ADDRESS})
    starting = deepcopy(project)
    batch = parcel_preview_batch("synthetic-im", project, {})
    assert batch.indexes == (1,)
    result = legal_pod.run_legal_pod_use_case("synthetic-im", project, persist=False, parcel_batch=batch)
    assert project == starting
    assert result["parcelBatch"]["totalParcels"] == 1
    row = result["parcelBatch"]["rows"][0]
    assert row["status"] == row["landUseStatus"] == "confirmed"
    assert row["parcelScope"] == "representative_address"
    assert "대표 주소" in row["parcelLabel"]
    assert row["address"] == CANONICAL_ADDRESS
    assert row["pnu"] == PNU
    assert LOCATOR in row["sourceLocators"]
    assert row["zoning"] == "제2종일반주거지역"
    assert not result.get("buildableEnvelope")


@pytest.mark.parametrize("response", [
    {"pnu": PNU[:-1] + "6", "jibun": "123-46", "addr": CADASTRAL_ADDRESS[:-1] + "6"},
    {"pnu": PNU, "jibun": "123-45", "addr": "서울특별시 광진구 상봉동 123-45"},
    {"pnu": PNU, "jibun": "123-45"},
])
def test_invalid_official_match_stays_out_of_legal_pod(project, monkeypatch, response):
    setup_public_preview(monkeypatch, response)
    starting = deepcopy(project)
    batch = parcel_preview_batch("synthetic-im", project, {})
    result = legal_pod.run_legal_pod_use_case("synthetic-im", project, persist=False, parcel_batch=batch)
    row = result["parcelBatch"]["rows"][0]
    assert row["status"] == "failed"
    assert row["pnu"] is None and row["zoning"] is None
    assert project == starting


def test_no_batch_legal_and_chief_handoff_consume_explicit_representative(project, monkeypatch):
    from use_cases import chief_pod_preflight, chief_preflight_review

    setup_public_preview(monkeypatch, {"pnu": PNU, "jibun": "123-45", "addr": CADASTRAL_ADDRESS})
    monkeypatch.setattr(chief_pod_preflight, "vworld_configured", lambda: True)
    original = deepcopy(project)
    no_batch = legal_pod.run_legal_pod_use_case("synthetic-im", project, persist=False)
    assert no_batch["legalReview"]["parcelLegalReviews"][0]["pnu"] == PNU
    preflight = chief_preflight_review.run_chief_preflight_review("synthetic-im", project)
    projected = preflight["resumeState"]["pods"]["land_legal"]["result"]["legalPermitReview"]
    assert projected["parcelLegalReviews"][0]["pnu"] == PNU
    assert not projected.get("buildableEnvelope")
    assert project == original


def test_representative_fallback_does_not_replace_an_imported_ledger_or_write_in_batch(project):
    assert canonical_project_parcel_rows(project)[0]["lotNumber"] == "123-45"
    summary, updates = resolve_parcel_rows(project, "synthetic-im", resolver=lambda address: pytest.fail("Not a ledger"))
    assert summary["totalParcels"] == 0 and updates == {}
    project["land_acquisition"] = [{"lotNumber": "9-1", "addressFragment": "서울 중랑구 상봉동 9-1"}]
    assert [row["lotNumber"] for row in canonical_project_parcel_rows(project)] == ["9-1"]


@pytest.mark.parametrize("second_address", [None, CADASTRAL_ADDRESS, "서울 중랑구 상봉동 9-1"])
def test_preview_mines_verified_tenant_im_pdf_without_parser_run(monkeypatch, second_address):
    from types import SimpleNamespace

    from db.repositories import upload_archive_repository
    from db.repositories.request_project_repository import project_request_scope

    accessed = []

    class AuthorizedArchive:
        def resolve_download_metadata(self, project_id, document):
            assert project_id == "synthetic-im"
            archive_id = document["archiveId"]
            accessed.append(archive_id)
            return {
                "archiveTenantId": "tenant-a",
                "archiveBackend": "gcs",
                "archiveIntegrityStatus": "verified",
                "content": im_pdf() if archive_id == "im" else im_pdf(second_address),
            }

    def document(archive_id, tenant="tenant-a", kind="investment_committee_memo"):
        return {
            "archiveId": archive_id, "originalFileName": f"{archive_id}.pdf",
            "archiveTenantId": tenant, "documentType": kind,
        }

    project = {
        "project": {"id": "synthetic-im"},
        "source_documents": [document("other-tenant", "tenant-b"), document("unclassified", kind="unknown"), document("im")],
    }
    if second_address:
        project["source_documents"].append(document("other-site"))
    starting = deepcopy(project)
    monkeypatch.setenv("REALYTICS_STORAGE_BACKEND", "postgres")
    monkeypatch.setattr(upload_archive_repository, "UploadArchiveRepository", AuthorizedArchive)
    with project_request_scope(lambda: SimpleNamespace(tenant_id="tenant-a")):
        projected = with_mined_representative_address("synthetic-im", project)
    assert project == starting
    assert accessed == (["im", "other-site"] if second_address else ["im"])
    rows = canonical_project_parcel_rows(projected)
    if second_address and second_address != CADASTRAL_ADDRESS:
        assert rows == [] and projected is project
    else:
        assert projected["land"]["address"] == CANONICAL_ADDRESS
        assert rows[0]["parcelSourceLocators"] == [{
            "sourceType": "document_page", "sourceDocumentId": "im", "pageNumber": 2,
            "reference": CANONICAL_ADDRESS,
        }]


@pytest.mark.parametrize(
    ("title", "memo_location", "expected"), [
        ("상봉동", CADASTRAL_ADDRESS, CANONICAL_ADDRESS),
        ("상봉동 사업 검토", "서울특별시 중구 충무로3가 123-45", None),
        ("업무 검토 3차", CADASTRAL_ADDRESS, None),
    ],
)
def test_mislabeled_im_pdf_requires_project_location_corroboration(monkeypatch, title, memo_location, expected):
    from types import SimpleNamespace

    from db.repositories import upload_archive_repository
    from db.repositories.request_project_repository import project_request_scope

    accessed = []

    class AuthorizedArchive:
        def resolve_download_metadata(self, project_id, document):
            accessed.append(document["archiveId"])
            assert project_id == "synthetic-im"
            return {
                "archiveTenantId": "tenant-a", "archiveBackend": "gcs",
                "archiveIntegrityStatus": "verified", "content": im_pdf(memo_location),
            }

    def document(name, archive_id):
        return {
            "archiveId": archive_id, "originalFileName": name,
            "archiveTenantId": "tenant-a", "documentType": "feasibility_workbook",
        }

    project = {
        "project": {"id": "synthetic-im", "name": title},
        "source_documents": [
            document("투자심사위원회_부의안건_합성.pdf", "im"),
            document("예상사업수지_미분류.pdf", "unrelated"),
        ],
    }
    original = deepcopy(project)
    monkeypatch.setenv("REALYTICS_STORAGE_BACKEND", "postgres")
    monkeypatch.setattr(upload_archive_repository, "UploadArchiveRepository", AuthorizedArchive)
    with project_request_scope(lambda: SimpleNamespace(tenant_id="tenant-a")):
        projected = with_mined_representative_address("synthetic-im", project)
    assert project == original
    assert accessed == ["im"]
    address = (projected.get("land") or {}).get("address")
    assert address == (memo_location if expected else None)
    if memo_location != CADASTRAL_ADDRESS:
        assert mine_addresses_from_text(memo_location)[0]["address"] == memo_location


def test_intake_lookup_rejects_neighbors_and_never_uses_dong_centroid(monkeypatch):
    six = PNU[:-1] + "6"
    queried = []

    def geocode(address, **kwargs):
        queried.append(address)
        return {"lng": 127.1, "lat": 37.5}, {"status": "ok"}

    monkeypatch.setattr(intake_finalize, "vworld_configured", lambda _: True)
    monkeypatch.setattr(intake_finalize, "geocode_address", geocode)
    monkeypatch.setattr(intake_finalize, "fetch_parcel_by_point", lambda *a, **kw: (
        {"type": "Polygon"}, {"status": "resolved", "properties": {"pnu": six, "addr": CADASTRAL_ADDRESS}},
    ))
    rejected = intake_finalize.resolve_address_to_parcel(ADDRESS)
    assert rejected["status"] == "parcel_mismatch" and "pnu" not in rejected
    assert queried == [CANONICAL_ADDRESS]

    monkeypatch.setattr(intake_finalize, "fetch_parcel_by_point", lambda *a, **kw: (
        {"type": "Polygon"}, {"status": "resolved", "properties": {"pnu": PNU, "addr": CADASTRAL_ADDRESS}},
    ))
    verified = intake_finalize.resolve_address_to_parcel(ADDRESS)
    assert verified["status"] == "resolved" and verified["pnu"] == PNU

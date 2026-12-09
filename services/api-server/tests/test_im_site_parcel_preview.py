from copy import deepcopy
from pathlib import Path

import fitz
import pytest

from integrations import vworld
from integrations.land_data_connectors import LandDataConnectorRouter
from use_cases import intake_finalize, legal_pod
from use_cases.address_mining import mine_addresses_from_text
from use_cases.land_legal_preview import parcel_preview_batch, with_mined_parcel_candidates, with_mined_representative_address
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


@pytest.mark.parametrize("dong_code", [None, DONG_CODE])
def test_eum_restores_read_only_preview_and_preflight_on_vworld_outage(project, monkeypatch, dong_code):
    from use_cases import chief_pod_preflight, parcel_pnu_resolution

    setup_public_preview(monkeypatch, {})
    monkeypatch.setattr(legal_pod, "is_hardened_environment", lambda: True)
    monkeypatch.setattr(chief_pod_preflight, "is_hardened_environment", lambda: True)
    monkeypatch.setattr(vworld, "resolve_legal_dong_code", lambda *a, **kw: dong_code)
    monkeypatch.setattr(vworld, "fetch_parcel_by_pnu", lambda *a, **kw: (None, {"status": "error"}))
    monkeypatch.setattr(intake_finalize, "vworld_configured", lambda _: True)
    monkeypatch.setattr(intake_finalize, "geocode_address", lambda *a, **kw: (None, {"status": "error"}))
    source_url = f"https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?isNoScr=script&mode=search&pnu={PNU}"
    queried = []

    def public_address(address, *, timeout):
        queried.append(address)
        assert timeout <= 2.0
        return {"pnu": PNU, "address": CADASTRAL_ADDRESS, "lotNumber": "123-45", "sourceUrl": source_url}, "resolved"

    def planning_unavailable(self, parcels, **options):
        assert options["allow_eum_land_use"] and parcels[0]["pnu"] == PNU
        return {"diagnostics": [{"pnu": PNU, "connector": "land_use_planning", "status": "fetch_failed"}]}

    monkeypatch.setattr(LandDataConnectorRouter, "fetch_records_for_parcels", planning_unavailable)
    monkeypatch.setattr(parcel_pnu_resolution, "lookup_jibun_pnu", public_address)
    starting = deepcopy(project)
    batch = parcel_preview_batch("synthetic-im", project, {})
    preview = legal_pod.run_legal_pod_use_case("synthetic-im", project, persist=False, parcel_batch=batch)
    row = preview["parcelBatch"]["rows"][0]
    assert (row["pnu"], row["pnuEvidenceScope"], row["status"]) == (PNU, "address_identity", "confirmed")
    assert row["landUseStatus"] == "failed" and row["zoning"] is None
    assert LOCATOR in row["sourceLocators"]
    assert any(item.get("sourceUrl") == source_url for item in row["sourceLocators"])
    assert not preview.get("buildableEnvelope")

    projection = deepcopy(project)
    confirmed, lookup = chief_pod_preflight._confirmed_parcels("synthetic-im", projection, allow_live=True)
    assert confirmed == {PNU} and lookup["status"] == "checked"
    # The in-memory receipt should preserve identity when zoning cannot be checked.
    refreshed, _ = chief_pod_preflight._confirmed_parcels(
        "synthetic-im", projection, allow_live=False, reviewed_pnus=frozenset(confirmed),
    )
    assert refreshed == confirmed
    assert queried == [CANONICAL_ADDRESS, CANONICAL_ADDRESS]
    assert project == starting


def test_vworld_explicit_cadastral_conflict_does_not_become_eum_match(project, monkeypatch):
    from use_cases import parcel_pnu_resolution

    def unexpected(*args, **kwargs):
        pytest.fail("An authoritative vacant or mismatched result cannot be replaced by fallback")

    monkeypatch.setattr(parcel_pnu_resolution, "lookup_jibun_pnu", unexpected)
    summary, _ = resolve_parcel_rows(
        project, "synthetic-im", parcel_indexes={1}, allow_eum_address=True,
        dong_code_resolver=lambda address: DONG_CODE, pnu_lookup=lambda pnu: {"status": "not_found"},
    )
    assert summary["resolvedCount"] == 0
    assert summary["results"][0]["reason"] == "not_in_current_cadastre"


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


def test_parcel_preview_groups_document_candidates_with_all_source_pages(monkeypatch):
    from use_cases import address_mining

    references = [
        {"address": "서울특별시 중랑구 상봉동 107-6", "provenance": {"source": "document_text", "sourceDocumentId": "one", "pageNumber": 2}},
        {"address": "서울특별시 중랑구 상봉동 107-7", "provenance": {"source": "document_text", "sourceDocumentId": "two", "pageNumber": 3}},
        {"address": "서울특별시 중랑구 상봉동 107-6", "provenance": {"source": "document_text", "sourceDocumentId": "two", "pageNumber": 4}},
    ]
    monkeypatch.setattr(address_mining, "mine_project_address_candidates", lambda *_args, **_kwargs: references)
    source = {"project": {"id": "p", "name": "상봉동"}}
    projected = with_mined_parcel_candidates("p", source)
    assert "landLedger" not in source
    rows = canonical_project_parcel_rows(projected)
    assert [row["lotNumber"] for row in rows] == ["107-6", "107-7"]
    assert all(row["parcelScope"] == "document_address_candidate" for row in rows)
    assert [locator["pageNumber"] for locator in rows[0]["parcelSourceLocators"]] == [2, 4]
    batch = parcel_preview_batch("p", projected, {})
    assert batch.scope == "document_address_candidates" and batch.indexes == (1, 2)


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



def scan_pdf():
    with fitz.open() as native, fitz.open() as scan:
        original = native.new_page()
        original.insert_text((40, 60), CANONICAL_ADDRESS, fontname="korea")
        raster = original.get_pixmap().tobytes("png")
        scan.new_page().insert_text((40, 60), "투자 검토 자료", fontname="korea")
        for _ in range(3):
            page = scan.new_page()
            page.insert_image(page.rect, stream=raster)
        return scan.tobytes()


def test_verified_scan_only_first_two_pages_feed_detached_preview(monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace

    from db.repositories import upload_archive_repository
    from db.repositories.request_project_repository import project_request_scope
    from parsing_platform import local_pdf_reading
    from use_cases.address_mining import mine_project_address

    content = scan_pdf()
    digest = sha256(content).hexdigest()
    calls = []

    class AuthorizedArchive:
        def resolve_download_metadata(self, project_id, document):
            assert project_id == "scanned-im" and document["archiveId"] == digest
            return {
                "archiveTenantId": "tenant-a", "archiveBackend": "gcs",
                "archiveIntegrityStatus": "verified", "content": content,
            }

    def isolated(verified, number, directory, timeout, *, dpi):
        assert verified == content
        assert 0 < timeout <= local_pdf_reading.MAX_PAGE_TIMEOUT_SECONDS and dpi == 220
        calls.append(number)
        text = f"사업 위치: {CANONICAL_ADDRESS}" if number == 2 else "부속 자료"
        return {
            "pageNumber": number, "fileSha256": digest,
            "text": text, "textSha256": sha256(text.encode()).hexdigest(),
            "blocks": [{"text": text, "bbox": [10, 10, 250, 25]}],
        }

    monkeypatch.setenv("REALYTICS_STORAGE_BACKEND", "postgres")
    monkeypatch.setattr(upload_archive_repository, "UploadArchiveRepository", AuthorizedArchive)
    monkeypatch.setattr(local_pdf_reading, "verified_tessdata_dir", lambda: Path("."))
    monkeypatch.setattr(local_pdf_reading, "_run_ocr_page", isolated)
    source = {
        "project": {"id": "scanned-im", "name": "상봉동"},
        "source_documents": [{
            "archiveId": digest, "archiveTenantId": "tenant-a", "documentType": "business_plan",
            "originalFileName": "상봉_합성스캔.pdf",
        }],
    }
    with project_request_scope(lambda: SimpleNamespace(tenant_id="tenant-a")):
        assert mine_project_address("scanned-im", source, representative_only=True) is None
        assert not calls
        projected = with_mined_representative_address("scanned-im", source)
    assert calls == [2, 3]
    assert "land" not in source
    assert projected["land"]["address"] == CANONICAL_ADDRESS
    assert canonical_project_parcel_rows(projected)[0]["parcelSourceLocators"] == [{
        "sourceType": "document_page_ocr", "sourceDocumentId": digest, "pageNumber": 2,
        "reference": CANONICAL_ADDRESS,
    }]


def test_ocr_uses_one_deadline_and_four_slots_without_retaining_text(monkeypatch, caplog):
    from parsing_platform import local_pdf_reading
    from use_cases import address_mining

    monkeypatch.setattr(address_mining, "monotonic", lambda: 100.0)
    calls = []

    def reader(content, *, source_sha256, deadline, max_pages):
        calls.append((source_sha256, deadline, max_pages))
        if source_sha256 == "a" * 64:
            return [(2, CANONICAL_ADDRESS), (4, "다른 내용")]
        return [(1, "부속 자료"), (2, "다른 내용")]

    monkeypatch.setattr(local_pdf_reading, "read_verified_scan_page_text", reader)
    sources = [({"documentType": "business_plan"}, digit * 64, b"%PDF fake") for digit in "abc"]
    candidates = address_mining._mine_representative_ocr(sources, request_deadline=105.0)
    assert calls == [("a" * 64, 105.0, 2), ("b" * 64, 105.0, 2)]
    assert [(candidate["address"], candidate["provenance"]["pageNumber"]) for candidate in candidates] == [
        (CANONICAL_ADDRESS, 2),
    ]
    assert candidates[0]["provenance"]["source"] == "document_ocr"

    def timeout_on_second(content, *, source_sha256, deadline, max_pages):
        assert deadline == 140.0
        return [(2, CANONICAL_ADDRESS)] if source_sha256 == "a" * 64 else None

    monkeypatch.setattr(local_pdf_reading, "read_verified_scan_page_text", timeout_on_second)
    assert address_mining._mine_representative_ocr(sources) == []
    assert "OCR incomplete sources=3 completed_pages=1 elapsed_ms=0" in caplog.text
    assert CANONICAL_ADDRESS not in caplog.text


def test_scan_reader_rejects_changed_hash_and_expired_budget_before_worker(monkeypatch):
    from hashlib import sha256

    from parsing_platform import local_pdf_reading

    content = scan_pdf()
    monkeypatch.setattr(local_pdf_reading, "monotonic", lambda: 99.0)
    monkeypatch.setattr(local_pdf_reading, "_run_ocr_page", lambda *a, **kw: pytest.fail("Unexpected OCR call"))
    assert local_pdf_reading.read_verified_scan_page_text(
        content, source_sha256="0" * 64, deadline=100.0, max_pages=1,
    ) is None
    assert local_pdf_reading.read_verified_scan_page_text(
        content, source_sha256=sha256(content).hexdigest(), deadline=99.0, max_pages=1,
    ) is None



def test_scan_reader_logs_timeout_with_page_counts_and_without_source_text(monkeypatch, caplog):
    from hashlib import sha256

    from parsing_platform import local_pdf_reading

    content = scan_pdf()
    monkeypatch.setattr(local_pdf_reading, "monotonic", lambda: 99.0)
    monkeypatch.setattr(local_pdf_reading, "verified_tessdata_dir", lambda: Path("."))

    def timeout(*args, **kwargs):
        raise local_pdf_reading._OcrFailure("OCR_TIMEOUT")

    monkeypatch.setattr(local_pdf_reading, "_run_ocr_page", timeout)
    source_hash = sha256(content).hexdigest()
    assert local_pdf_reading.read_verified_scan_page_text(
        content, source_sha256=source_hash, deadline=100.0, max_pages=2,
    ) is None
    assert "code=OCR_TIMEOUT attempted_pages=1 completed_pages=0 elapsed_ms=0" in caplog.text
    assert source_hash not in caplog.text


def test_fully_scanned_sources_take_ocr_slots_before_image_appendices(monkeypatch):
    from hashlib import sha256
    from types import SimpleNamespace

    from db.repositories.request_project_repository import project_request_scope
    from parsing_platform import local_pdf_reading
    from use_cases import address_mining

    content = [b"%PDF mixed", b"%PDF scan1", b"%PDF scan2"]
    keys = [sha256(item).hexdigest() for item in content]
    mixed, scan1, scan2 = keys
    archive = dict(zip(keys, content))

    class AuthorizedArchive:
        def resolve_download_metadata(self, project_id, document):
            return {
                "archiveTenantId": "tenant-a", "archiveBackend": "gcs",
                "archiveIntegrityStatus": "verified", "content": archive[document["archiveId"]],
            }

    consulted = []

    def read(content, *, source_sha256, deadline, max_pages):
        consulted.append(source_sha256)
        assert max_pages == 2
        return [(1, ""), (2, CANONICAL_ADDRESS if source_sha256 == scan2 else "")]

    monkeypatch.setenv("REALYTICS_STORAGE_BACKEND", "postgres")
    monkeypatch.setattr(address_mining, "_pdf_text_bytes", lambda source: "intro" if source == archive[mixed] else "")
    monkeypatch.setattr(local_pdf_reading, "read_verified_scan_page_text", read)
    project = {"source_documents": [
        {"archiveId": key, "archiveTenantId": "tenant-a", "documentType": "business_plan", "originalFileName": f"{index}.pdf"}
        for index, key in enumerate(keys)
    ]}
    with project_request_scope(lambda: SimpleNamespace(tenant_id="tenant-a")):
        result = address_mining.mine_project_address(
            "scanned-im", project, upload_archive_repository=AuthorizedArchive(),
            representative_only=True, allow_ocr=True,
        )
    assert consulted == [scan1, scan2]
    assert result["address"] == CANONICAL_ADDRESS
    assert result["provenance"]["sourceDocumentId"] == scan2


def test_ocr_address_mining_rejects_split_and_incomplete_lot_numbers():
    from use_cases.address_mining import mine_addresses_from_text

    for text in ("서울특별시 중랑구 상봉동 1  2", "서울특별시 중랑구 상봉동 107 -",
                 "서울특별시 중랑구 상봉동 107-6 2"):
        assert mine_addresses_from_text(text, from_ocr=True) == []
    hits = mine_addresses_from_text("서울특별시 중랑구 상봉동 107-6\n2. 사업 개요", from_ocr=True)
    assert [hit["address"] for hit in hits] == ["서울특별시 중랑구 상봉동 107-6"]

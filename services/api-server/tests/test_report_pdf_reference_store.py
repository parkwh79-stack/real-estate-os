from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from db.object_storage import LocalObjectStorage
from use_cases.report_pdf_reference_store import (
    ReportPdfReferenceConflict,
    ReportPdfReferenceStore,
    ReportPdfReferenceUnavailable,
)


BASELINE = "a" * 64
TENANT = "tenant-reviewer"
PROJECT = "example/project"
RECEIPT = {"reviewedBy": "검토자", "pdfSha256": "b" * 64}


class ContractGcsStorage:
    """Test the store against the existing GCS adapter's create-only contract."""

    backend = "gcs"

    def __init__(self):
        self.objects = {}
        self.fail_before_commit = False
        self.fail_after_commit = False
        self.fail_lookup = False
        self.fail_read = False

    def put(self, key, content, *, content_type):
        assert content_type == "application/json"
        if self.fail_before_commit:
            raise RuntimeError("simulated permission outage")
        existing = self.objects.setdefault(key, content)
        if existing != content or self.fail_after_commit:
            raise RuntimeError("simulated conflict or ambiguous write")

    def exists(self, key):
        if self.fail_lookup:
            raise RuntimeError("simulated metadata outage")
        return key in self.objects

    def get(self, key):
        if self.fail_read:
            raise RuntimeError("simulated download outage")
        return self.objects[key]


@pytest.fixture(params=["local", "gcs"])
def object_storage(request, tmp_path):
    if request.param == "local":
        return LocalObjectStorage(tmp_path)
    return ContractGcsStorage()


def test_receipts_round_trip_and_are_scoped(object_storage, tmp_path):
    store = ReportPdfReferenceStore(object_storage)
    assert store.get(TENANT, PROJECT, BASELINE) is None
    assert store.register(TENANT, PROJECT, BASELINE, RECEIPT) == RECEIPT
    second_store = ReportPdfReferenceStore(object_storage)
    assert second_store.get(TENANT, PROJECT, BASELINE) == RECEIPT
    assert second_store.get("other-tenant", PROJECT, BASELINE) is None
    assert second_store.get(TENANT, "other-project", BASELINE) is None
    assert second_store.get(TENANT, PROJECT, "b" * 64) is None
    entries = (
        [path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*.json")]
        if isinstance(object_storage, LocalObjectStorage)
        else list(object_storage.objects)
    )
    assert len(entries) == 1 and entries[0].startswith("report-publication/references/v1/")
    assert TENANT not in entries[0] and PROJECT not in entries[0]


def test_registration_is_idempotent_only_for_the_exact_receipt(object_storage):
    store = ReportPdfReferenceStore(object_storage)
    result = store.register(TENANT, PROJECT, BASELINE, RECEIPT)
    result["reviewedBy"] = "다른 사람"
    assert store.register(TENANT, PROJECT, BASELINE, dict(reversed(list(RECEIPT.items())))) == RECEIPT
    with pytest.raises(ReportPdfReferenceConflict):
        store.register(TENANT, PROJECT, BASELINE, {**RECEIPT, "reviewedBy": "다른 사람"})
    assert store.get(TENANT, PROJECT, BASELINE) == RECEIPT


@pytest.mark.parametrize("invalid", [None, "../x", "a" * 63, "A" * 64, "g" * 64, "a" * 64 + "\n"])
def test_invalid_baseline_identifier_rejected_before_io(tmp_path, invalid):
    store = ReportPdfReferenceStore(LocalObjectStorage(tmp_path))
    with pytest.raises(ReportPdfReferenceConflict):
        store.get(TENANT, PROJECT, invalid)
    assert not list(tmp_path.iterdir())


def test_invalid_receipt_rejected_before_io(tmp_path):
    store = ReportPdfReferenceStore(LocalObjectStorage(tmp_path))
    with pytest.raises(ReportPdfReferenceConflict):
        store.register(TENANT, PROJECT, BASELINE, {"invalid": float("nan")})
    assert not list(tmp_path.iterdir())


def test_two_local_writers_publish_one_complete_receipt(tmp_path):
    storage = LocalObjectStorage(tmp_path)
    ready = Barrier(2)
    receipts = [{"reviewer": str(index), "note": "긴 검토 내용" * 25_000} for index in range(2)]

    def register(receipt):
        store = ReportPdfReferenceStore(storage)
        ready.wait(timeout=10)
        try:
            return store.register(TENANT, PROJECT, BASELINE, receipt)
        except ReportPdfReferenceConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(register, receipts))
    winners = [result for result in results if result is not None]
    assert len(winners) == 1 and winners[0] in receipts
    assert ReportPdfReferenceStore(storage).get(TENANT, PROJECT, BASELINE) == winners[0]
    assert not list(tmp_path.rglob(".reference-*"))


def test_noncanonical_record_does_not_appear_missing_or_pass_validation():
    storage = ContractGcsStorage()
    store = ReportPdfReferenceStore(storage)
    store.register(TENANT, PROJECT, BASELINE, RECEIPT)
    key = next(iter(storage.objects))
    storage.objects[key] = b'{"duplicate":1,"duplicate":2}'
    with pytest.raises(ReportPdfReferenceUnavailable):
        store.get(TENANT, PROJECT, BASELINE)
    with pytest.raises(ReportPdfReferenceUnavailable):
        store.register(TENANT, PROJECT, BASELINE, RECEIPT)
    assert storage.objects[key] == b'{"duplicate":1,"duplicate":2}'


def test_gcs_ambiguous_write_succeeds_only_with_matching_committed_bytes():
    storage = ContractGcsStorage()
    storage.fail_before_commit = True
    store = ReportPdfReferenceStore(storage)
    with pytest.raises(ReportPdfReferenceUnavailable):
        store.register(TENANT, PROJECT, BASELINE, RECEIPT)
    assert not storage.objects
    storage.fail_before_commit = False
    storage.fail_after_commit = True
    assert store.register(TENANT, PROJECT, BASELINE, RECEIPT) == RECEIPT


@pytest.mark.parametrize("failure", ["fail_lookup", "fail_read"])
def test_gcs_read_failure_does_not_appear_missing(failure):
    storage = ContractGcsStorage()
    store = ReportPdfReferenceStore(storage)
    store.register(TENANT, PROJECT, BASELINE, RECEIPT)
    setattr(storage, failure, True)
    with pytest.raises(ReportPdfReferenceUnavailable, match="could not be loaded"):
        store.get(TENANT, PROJECT, BASELINE)


def test_unsupported_backend_never_uses_potentially_overwriting_put():
    storage = ContractGcsStorage()
    storage.backend = "s3"
    store = ReportPdfReferenceStore(storage)
    with pytest.raises(ReportPdfReferenceUnavailable):
        store.get(TENANT, PROJECT, BASELINE)
    with pytest.raises(ReportPdfReferenceUnavailable):
        store.register(TENANT, PROJECT, BASELINE, RECEIPT)
    assert not storage.objects

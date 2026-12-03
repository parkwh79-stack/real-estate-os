"""Create-only storage for reviewed report PDF references."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from db.object_storage import LocalObjectStorage, ObjectStorage, sha256_bytes


class ReportPdfReferenceUnavailable(RuntimeError):
    """The reference could not be read or durably registered."""


class ReportPdfReferenceConflict(ValueError):
    """An invalid registration or a different receipt already exists."""


class ReportPdfReferenceStore:
    """Keep immutable, tenant- and project-bound receipts separate from uploads."""

    def __init__(self, object_storage: ObjectStorage):
        self._storage = object_storage

    def get(self, tenant_id: str, project_id: str, baseline_id: str) -> dict | None:
        key = self._key(tenant_id, project_id, baseline_id)
        content = self._read(key)
        return self._decode(content) if content is not None else None

    def register(self, tenant_id: str, project_id: str, baseline_id: str, receipt: dict) -> dict:
        key = self._key(tenant_id, project_id, baseline_id)
        content = self._encode(receipt)
        try:
            self._put_if_absent(key, content)
        except ReportPdfReferenceUnavailable:
            raise
        except Exception:
            # A competing writer or a transient response failure can leave a
            # committed object. Only the authoritative bytes resolve the write.
            pass
        saved = self._read(key)
        if saved is None:
            raise ReportPdfReferenceUnavailable("The reviewed PDF reference could not be saved.")
        registered = self._decode(saved)
        if saved != content:
            raise ReportPdfReferenceConflict("A different receipt already exists for this PDF reference.")
        return registered

    @staticmethod
    def _key(tenant_id: str, project_id: str, baseline_id: str) -> str:
        if not isinstance(baseline_id, str) or not re.fullmatch("[0-9a-f]{64}", baseline_id):
            raise ReportPdfReferenceConflict("The PDF reference identifier is invalid.")
        if not all(isinstance(value, str) and value.strip() for value in (tenant_id, project_id)):
            raise ReportPdfReferenceConflict("A tenant and project are required for a PDF reference.")
        try:
            scope = json.dumps([tenant_id, project_id, baseline_id], ensure_ascii=False, separators=(",", ":"))
            key = sha256_bytes(scope.encode("utf-8"))
        except UnicodeError:
            raise ReportPdfReferenceConflict("The PDF reference scope is invalid.") from None
        return f"report-publication/references/v1/{key}.json"

    @staticmethod
    def _encode(receipt: dict) -> bytes:
        if not isinstance(receipt, dict):
            raise ReportPdfReferenceConflict("The PDF reference receipt must be a JSON object.")
        try:
            content = json.dumps(
                receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
            if json.loads(content) != receipt:
                raise ValueError("Lossy JSON encoding")
        except (TypeError, ValueError, RecursionError):
            raise ReportPdfReferenceConflict("The PDF reference receipt is invalid.") from None
        return content

    @classmethod
    def _decode(cls, content: bytes) -> dict:
        try:
            receipt = json.loads(content)
            if cls._encode(receipt) != content:
                raise ValueError("Noncanonical record")
        except (TypeError, ValueError, RecursionError):
            raise ReportPdfReferenceUnavailable("The stored PDF reference receipt is invalid.") from None
        return receipt

    def _read(self, key: str) -> bytes | None:
        try:
            if isinstance(self._storage, LocalObjectStorage):
                try:
                    return self._storage.get(key)
                except FileNotFoundError:
                    return None
            if self._storage.backend == "gcs":
                return self._storage.get(key) if self._storage.exists(key) else None
        except Exception:
            raise ReportPdfReferenceUnavailable("The reviewed PDF reference could not be loaded.") from None
        raise ReportPdfReferenceUnavailable("The storage backend does not support immutable PDF references.")

    def _put_if_absent(self, key: str, content: bytes) -> None:
        if isinstance(self._storage, LocalObjectStorage):
            target = self._storage._resolve(key)
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = None
            try:
                with NamedTemporaryFile(dir=target.parent, prefix=".reference-", delete=False) as pending:
                    temporary_path = Path(pending.name)
                    pending.write(content)
                    pending.flush()
                    os.fsync(pending.fileno())
                # Link the completed file in one operation without replacement.
                os.link(temporary_path, target)
            finally:
                if temporary_path is not None:
                    temporary_path.unlink(missing_ok=True)
            return
        if self._storage.backend == "gcs":
            # GCSObjectStorage.put applies if_generation_match=0.
            self._storage.put(key, content, content_type="application/json")
            return
        raise ReportPdfReferenceUnavailable("The storage backend does not support immutable PDF references.")

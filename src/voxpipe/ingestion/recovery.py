"""Lease recovery and failed-session artifact reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from uuid import uuid4

from voxpipe.ingestion.repository import IngestionRepositoryPort
from voxpipe.ingestion.service import (
    IngestionFailed,
    IngestionInProgress,
    IngestionService,
)
from voxpipe.storage.ports import ObjectNotFoundError, ObjectStoragePort
from voxpipe.storage.staging import remove_staged_source


@dataclass(frozen=True, slots=True)
class RecoveryItem:
    session_id: str
    outcome: str
    error_code: str | None = None


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    items: tuple[RecoveryItem, ...]

    @property
    def recovered(self) -> int:
        return sum(item.outcome == "recovered" for item in self.items)

    @property
    def failed(self) -> int:
        return sum(item.outcome == "failed" for item in self.items)

    @property
    def skipped(self) -> int:
        return sum(item.outcome == "skipped" for item in self.items)


class IngestionRecoveryWorker:
    """Resumes sessions whose worker lease is absent or has expired."""

    def __init__(
        self,
        *,
        repository: IngestionRepositoryPort,
        service: IngestionService,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._repository = repository
        self._service = service
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def run(self, *, tenant_id: str | None = None, limit: int = 100) -> RecoveryReport:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        now = self._clock()
        if now.tzinfo is None:
            raise ValueError("clock must return a timezone-aware datetime")
        now_text = now.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        sessions = self._repository.list_recoverable_sessions(now_text, limit, tenant_id=tenant_id)
        items: list[RecoveryItem] = []

        for session in sessions:
            session_id = session["session_id"]
            try:
                self._service.resume_session(session["tenant_id"], session_id)
            except IngestionInProgress:
                items.append(RecoveryItem(session_id, "skipped"))
            except IngestionFailed as error:
                items.append(RecoveryItem(session_id, "failed", error.code))
            except Exception:
                items.append(RecoveryItem(session_id, "failed", "INGESTION_RECOVERY_ERROR"))
            else:
                items.append(RecoveryItem(session_id, "recovered"))

        return RecoveryReport(tuple(items))


@dataclass(frozen=True, slots=True)
class ReconciliationItem:
    session_id: str
    asset_deleted: bool
    object_deleted: bool
    error_code: str | None = None
    staging_deleted: bool = False


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    items: tuple[ReconciliationItem, ...]
    retention_deleted: int = 0
    retention_errors: int = 0
    erasure_completed: int = 0
    erasure_errors: int = 0

    @property
    def cleaned(self) -> int:
        return sum(item.error_code is None and (item.asset_deleted or item.object_deleted or item.staging_deleted) for item in self.items) + self.retention_deleted + self.erasure_completed

    @property
    def errors(self) -> int:
        return sum(item.error_code is not None for item in self.items) + self.retention_errors + self.erasure_errors


MAX_ERASURE_ATTEMPTS = 10


class IngestionOrphanReconciler:
    """Reconcile terminal session artifacts and server-assigned asset retention."""

    def __init__(
        self,
        *,
        repository: IngestionRepositoryPort,
        object_store: ObjectStoragePort,
        staging_root: str | Path | None,
        storage_provider: str = "local",
    ) -> None:
        if storage_provider not in {"local", "s3_compatible"}:
            raise ValueError("unsupported storage provider")
        self._repository = repository
        self._object_store = object_store
        self._storage_provider = storage_provider
        self._staging_root = Path(staging_root).expanduser() if staging_root is not None else None

    def _reconcile_erasures(
        self, *, tenant_id: str | None, limit: int, now: datetime, now_text: str,
    ) -> tuple[int, int]:
        if tenant_id is None:
            # PostgreSQL RLS deliberately forbids unscoped erasure scans.
            return 0, 0
        worker_id = str(uuid4())
        lease_expires = (now + timedelta(minutes=5)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        claimed = self._repository.claim_pending_erasures(
            tenant_id, worker_id, now_text, lease_expires, limit,
        )
        completed = 0
        errors = 0
        for erasure in claimed:
            tenant = str(erasure["tenant_id"])
            session_id = str(erasure["session_id"])
            asset_id = str(erasure["asset_id"]) if erasure.get("asset_id") is not None else None
            erasure_id = str(erasure["erasure_id"])
            staging_deleted = False
            object_deleted = not bool(asset_id)
            asset_deleted = False
            error_code: str | None = None
            failure_stage = "load_session"
            try:
                with self._repository.erasure_guard(tenant, session_id, asset_id):
                    if self._repository.has_active_legal_hold(tenant, session_id, asset_id):
                        deferred = self._repository.defer_erasure_for_legal_hold(
                            tenant, erasure_id, worker_id, now_text,
                        )
                        if not deferred:
                            raise RuntimeError("erasure lease was lost while deferring for legal hold")
                        continue
                    session = self._repository.get_session(tenant, session_id)
                    if session is None:
                        raise ValueError("erasure session metadata is missing")
                    failure_stage = "delete_staging"
                    reference = session.get("staging_reference")
                    if reference:
                        backend = session.get("staging_backend", "local")
                        if backend == "local":
                            if self._staging_root is None:
                                raise ValueError("local staging root is not configured")
                            staging_deleted = remove_staged_source(
                                self._staging_root, tenant, session_id, reference,
                                include_temporary=True,
                            )
                        elif backend == "s3_compatible":
                            expected = f"staging/v1/{tenant}/{session_id}/source"
                            if self._storage_provider != "s3_compatible" or reference != expected:
                                raise ValueError("S3 staging reference does not match the session identity")
                            self._object_store.delete(reference)
                            try:
                                self._object_store.head(reference)
                            except ObjectNotFoundError:
                                staging_deleted = True
                            else:
                                raise OSError("staging object remains after delete")
                        else:
                            raise ValueError("unsupported staging backend")

                    if asset_id:
                        failure_stage = "delete_source_object"
                        asset = self._repository.get_asset(tenant, asset_id)
                        storage = (asset or {}).get("storage") or {}
                        object_key = storage.get("object_key") or f"tenant/{tenant}/assets/{asset_id}/source"
                        self._object_store.delete(object_key)
                        try:
                            self._object_store.head(object_key)
                        except ObjectNotFoundError:
                            object_deleted = True
                        else:
                            raise OSError("durable object remains after delete")

                        failure_stage = "delete_asset_metadata"
                        asset_deleted = self._repository.delete_asset(tenant, asset_id)
                        if self._repository.get_asset(tenant, asset_id) is not None:
                            raise OSError("asset metadata remains after delete")
                    failure_stage = "record_completion_audit"
                    self._repository.record_audit_event(
                        tenant, session_id, asset_id, "asset.erasure_local_data_verified", "succeeded", None,
                        {"staging_deleted": staging_deleted, "asset_deleted": asset_deleted,
                         "object_deleted": object_deleted},
                    )
                    # Replace the session payload with a minimal tombstone so source
                    # metadata, checksums and private staging references do not linger.
                    tombstone = {
                        "schema_version": "1.0.0",
                        "session_id": session_id,
                        "tenant_id": tenant,
                        "state": "cancelled",
                        "erasure_id": erasure_id,
                        "erasure_requested_at": session.get("erasure_requested_at"),
                        "erasure_completed_at": now_text,
                        "staging_cleanup_completed_at": now_text,
                        "updated_at": now_text,
                    }
                    failure_stage = "redact_session"
                    self._repository.update_session(
                        tenant, session_id, session["state"], tombstone,
                    )
                    failure_stage = "finalize_ledger"
                    finished = self._repository.finish_erasure(
                        tenant, erasure_id, worker_id,
                        completed=True, error_code=None, now=now_text, retry_at=now_text,
                    )
                    if not finished:
                        raise RuntimeError("erasure lease was lost before completion was recorded")
                    completed += 1
            except Exception as error:
                error_code = "ASSET_ERASURE_CLEANUP_FAILED"
                errors += 1
                try:
                    self._repository.record_audit_event(
                        tenant, session_id, asset_id, "asset.erasure_cleanup", "failed",
                        error_code, {"staging_deleted": staging_deleted,
                                     "asset_deleted": asset_deleted, "object_deleted": object_deleted,
                                     "failure_stage": failure_stage, "failure_class": type(error).__name__},
                    )
                except Exception:
                    pass
                retry_seconds = min(3600, 2 ** min(int(erasure.get("attempts", 1)), 10))
                retry_at = (now + timedelta(seconds=retry_seconds)).isoformat(
                    timespec="milliseconds"
                ).replace("+00:00", "Z")
                try:
                    self._repository.finish_erasure(
                        tenant, erasure["erasure_id"], worker_id,
                        completed=False,
                        terminal=int(erasure.get("attempts", 1)) >= MAX_ERASURE_ATTEMPTS,
                        error_code=error_code, now=now_text, retry_at=retry_at,
                    )
                except Exception:
                    pass
        return completed, errors

    def run(self, *, tenant_id: str | None = None, limit: int = 100) -> ReconciliationReport:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        now = datetime.now(timezone.utc)
        now_text = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        erasure_completed, erasure_errors = self._reconcile_erasures(
            tenant_id=tenant_id, limit=limit, now=now, now_text=now_text,
        )
        expired_candidates = self._repository.list_expired_sessions(now_text, limit, tenant_id)
        for candidate in expired_candidates:
            expired = dict(candidate)
            prior_state = expired["state"]
            expired["state"] = "expired"
            expired.pop("lease", None)
            expired["updated_at"] = now_text
            try:
                self._repository.update_session(
                    expired["tenant_id"], expired["session_id"], prior_state, expired
                )
                self._repository.record_audit_event(
                    expired["tenant_id"], expired["session_id"], expired.get("asset_id"),
                    "ingestion.expired", "succeeded", "INGESTION_SESSION_EXPIRED",
                    {"prior_state": prior_state},
                )
            except Exception:
                continue

        sessions: list[dict] = []
        seen: set[str] = set()
        for state in ("failed", "expired", "cancelled", "completed"):
            remaining = limit - len(sessions)
            if remaining <= 0:
                break
            for session in self._repository.list_sessions_by_state(state, remaining, tenant_id=tenant_id):
                if session["session_id"] not in seen:
                    seen.add(session["session_id"])
                    sessions.append(session)

        items: list[ReconciliationItem] = []
        for session in sessions:
            # Erasure tombstones intentionally retain no asset_id or source metadata.
            if session.get("erasure_id"):
                continue
            tenant = session["tenant_id"]
            session_id = session["session_id"]
            asset_id = session["asset_id"]
            with self._repository.erasure_guard(tenant, session_id, asset_id):
                if self._repository.has_active_legal_hold(tenant, session_id, asset_id):
                    continue
                completed = session["state"] == "completed"
                object_key = f"tenant/{tenant}/assets/{asset_id}/source"
                asset_deleted = False
                object_deleted = False
                staging_deleted = False
                error_code: str | None = None

                try:
                    reference = session.get("staging_reference")
                    if reference:
                        staging_backend = session.get("staging_backend", "local")
                        if staging_backend == "local":
                            if self._staging_root is None:
                                raise ValueError("local staging root is not configured")
                            staging_deleted = remove_staged_source(
                                self._staging_root, tenant, session_id, reference,
                                include_temporary=True,
                            )
                        elif staging_backend == "s3_compatible":
                            expected_reference = f"staging/v1/{tenant}/{session_id}/source"
                            if self._storage_provider != "s3_compatible" or reference != expected_reference:
                                raise ValueError("S3 staging reference does not match the session identity")
                            staging_deleted = self._object_store.delete(reference)
                        else:
                            raise ValueError("unsupported staging backend")
                except Exception:
                    error_code = "INGESTION_RECONCILE_STAGING_FAILED"

                if not completed:
                    try:
                        existing_asset = self._repository.get_asset(tenant, asset_id)
                        if existing_asset:
                            object_key = (existing_asset.get("storage") or {}).get("object_key") or object_key
                    except Exception:
                        error_code = error_code or "INGESTION_RECONCILE_METADATA_FAILED"
                    if error_code is None:
                        try:
                            object_deleted = self._object_store.delete(object_key)
                        except Exception:
                            error_code = "INGESTION_RECONCILE_OBJECT_FAILED"
                    if error_code is None:
                        try:
                            asset_deleted = self._repository.delete_asset(tenant, asset_id)
                        except Exception:
                            error_code = "INGESTION_RECONCILE_METADATA_FAILED"

                try:
                    self._repository.record_audit_event(
                        tenant, session_id, asset_id, "ingestion.cleanup",
                        "failed" if error_code else "succeeded", error_code,
                        {"staging_deleted": staging_deleted, "asset_deleted": asset_deleted,
                         "object_deleted": object_deleted},
                    )
                except Exception:
                    error_code = error_code or "INGESTION_AUDIT_WRITE_FAILED"

                if error_code is None:
                    cleaned = dict(session)
                    cleaned["staging_cleanup_completed_at"] = now_text
                    cleaned["updated_at"] = now_text
                    try:
                        self._repository.update_session(tenant, session_id, session["state"], cleaned)
                    except Exception:
                        error_code = "INGESTION_CLEANUP_STATE_UPDATE_FAILED"

                items.append(ReconciliationItem(
                    session_id=session_id, asset_deleted=asset_deleted,
                    object_deleted=object_deleted, error_code=error_code,
                    staging_deleted=staging_deleted,
                ))

        retention_deleted = 0
        retention_errors = 0
        for asset in self._repository.list_expired_assets(now_text, limit, tenant_id=tenant_id):
            tenant = asset["tenant_id"]
            asset_id = asset["asset_id"]
            with self._repository.erasure_guard(tenant, str(asset.get("session_id") or ""), asset_id):
                if self._repository.has_active_legal_hold(tenant, str(asset.get("session_id") or ""), asset_id):
                    continue
                object_key = (asset.get("storage") or {}).get("object_key")
                try:
                    if object_key:
                        self._object_store.delete(object_key)
                    self._repository.delete_asset(tenant, asset_id)
                    self._repository.record_audit_event(
                        tenant, asset.get("session_id"), asset_id,
                        "asset.retention_deleted", "succeeded", None,
                        {"retention_expires_at": asset.get("retention_expires_at")},
                    )
                    retention_deleted += 1
                except Exception:
                    retention_errors += 1
                    try:
                        self._repository.record_audit_event(
                            tenant, asset.get("session_id"), asset_id,
                            "asset.retention_deleted", "failed",
                            "ASSET_RETENTION_DELETE_FAILED", {},
                        )
                    except Exception:
                        pass

        return ReconciliationReport(tuple(items), retention_deleted, retention_errors, erasure_completed, erasure_errors)

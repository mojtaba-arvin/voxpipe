"""Tenant-scoped SQLite repository for ingestion sessions and audio assets."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Any, ContextManager, Protocol


class IngestionRepositoryError(Exception):
    code = "INGESTION_REPOSITORY_ERROR"


class IngestionRepositoryConflict(IngestionRepositoryError):
    code = "INGESTION_REPOSITORY_CONFLICT"


class IngestionRepositoryPort(Protocol):
    def create_or_get_session(self, session: dict[str, Any]) -> tuple[dict[str, Any], bool]: ...
    def get_session_by_idempotency(self, tenant_id: str, idempotency_key: str) -> dict[str, Any] | None: ...
    def get_session(self, tenant_id: str, session_id: str) -> dict[str, Any] | None: ...
    def update_session(self, tenant_id: str, session_id: str, expected_state: str, updated_session: dict[str, Any]) -> dict[str, Any]: ...
    def create_asset(self, asset: dict[str, Any]) -> dict[str, Any]: ...
    def get_asset(self, tenant_id: str, asset_id: str) -> dict[str, Any] | None: ...
    def delete_asset(self, tenant_id: str, asset_id: str) -> bool: ...
    def erasure_guard(self, tenant_id: str, session_id: str, asset_id: str | None = None) -> ContextManager[None]: ...
    def has_active_legal_hold(self, tenant_id: str, session_id: str, asset_id: str | None = None) -> bool: ...
    def defer_erasure_for_legal_hold(self, tenant_id: str, erasure_id: str, worker_id: str, now: str) -> bool: ...
    def claim_session(self, tenant_id: str, session_id: str, worker_id: str, now: str, lease_expires_at: str) -> dict[str, Any] | None: ...
    def list_recoverable_sessions(self, now: str, limit: int, tenant_id: str | None = None) -> list[dict[str, Any]]: ...
    def list_sessions_by_state(self, state: str, limit: int, tenant_id: str | None = None) -> list[dict[str, Any]]: ...
    def list_expired_sessions(self, now: str, limit: int = 100, tenant_id: str | None = None) -> list[dict[str, Any]]: ...
    def record_audit_event(self, tenant_id: str, session_id: str | None, asset_id: str | None, event_type: str, outcome: str, error_code: str | None = None, metadata: dict[str, Any] | None = None) -> None: ...
    def list_expired_assets(self, now: str, limit: int = 100, tenant_id: str | None = None) -> list[dict[str, Any]]: ...
    def claim_pending_erasures(self, tenant_id: str, worker_id: str, now: str, lease_expires_at: str, limit: int = 100) -> list[dict[str, Any]]: ...
    def finish_erasure(self, tenant_id: str, erasure_id: str, worker_id: str, *, completed: bool, terminal: bool = False, error_code: str | None, now: str, retry_at: str) -> bool: ...


class TranscriptRepositoryPort(Protocol):
    """Tenant-scoped immutable transcript persistence and lexical retrieval."""

    def create_transcript_revision(self, transcript: dict[str, Any]) -> dict[str, Any]: ...
    def get_transcript_revision(
        self, tenant_id: str, transcript_id: str, revision: int | None = None,
    ) -> dict[str, Any] | None: ...
    def search_transcript_segments(
        self, tenant_id: str, query: str, *, transcript_id: str | None = None,
        language: str | None = None, speaker_id: str | None = None,
        start_ms: int | None = None, end_ms: int | None = None,
        limit: int = 20, offset: int = 0,
    ) -> list[dict[str, Any]]: ...


class SQLiteIngestionRepository:
    """Single-node durable repository using SQLite and tenant-scoped queries."""

    def __init__(self, database_path: str | Path) -> None:
        self._path = Path(database_path).expanduser()
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self._path.is_symlink():
            raise ValueError("SQLite database path must not be a symbolic link")
        if not self._path.exists():
            descriptor = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(descriptor)
        if not self._path.is_file():
            raise ValueError("SQLite database path must be a regular file")
        self._path = self._path.resolve(strict=True)
        self._initialize()
        try:
            self._path.chmod(0o600)
        except OSError:
            pass

    def create_or_get_session(self, session: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        payload = self._dump(session)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """INSERT INTO ingestion_sessions
                    (session_id, tenant_id, idempotency_key, state, payload_json)
                    VALUES (?, ?, ?, ?, ?)""",
                    (session["session_id"], session["tenant_id"], session["idempotency_key"], session["state"], payload),
                )
            except sqlite3.IntegrityError:
                row = connection.execute(
                    """SELECT payload_json FROM ingestion_sessions
                    WHERE tenant_id = ? AND idempotency_key = ?""",
                    (session["tenant_id"], session["idempotency_key"]),
                ).fetchone()
                if row is None:
                    connection.rollback()
                    raise IngestionRepositoryConflict("session identifier already exists") from None
                existing = json.loads(row["payload_json"])
                connection.commit()
                return existing, False
            import uuid
            connection.execute(
                """INSERT INTO ingestion_audit_events
                (event_id, tenant_id, session_id, asset_id, event_type, outcome, metadata_json)
                VALUES (?, ?, ?, ?, 'ingestion.created', 'succeeded', ?)""",
                (str(uuid.uuid4()), session["tenant_id"], session["session_id"], session.get("asset_id"),
                 self._dump({"state": session["state"]})),
            )
            connection.commit()
            return session, True

    def get_session_by_idempotency(self, tenant_id: str, idempotency_key: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """SELECT payload_json FROM ingestion_sessions
                WHERE tenant_id = ? AND idempotency_key = ?""",
                (tenant_id, idempotency_key),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def get_session(self, tenant_id: str, session_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """SELECT payload_json FROM ingestion_sessions
                WHERE tenant_id = ? AND session_id = ?""",
                (tenant_id, session_id),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def update_session(
        self,
        tenant_id: str,
        session_id: str,
        expected_state: str,
        updated_session: dict[str, Any],
    ) -> dict[str, Any]:
        if updated_session.get("tenant_id") != tenant_id:
            raise IngestionRepositoryConflict("updated session tenant does not match repository scope")
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """UPDATE ingestion_sessions SET state = ?, payload_json = ?
                WHERE tenant_id = ? AND session_id = ? AND state = ?""",
                (updated_session["state"], self._dump(updated_session), tenant_id, session_id, expected_state),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                raise IngestionRepositoryConflict("session state changed concurrently")
            if expected_state != updated_session["state"]:
                import uuid
                connection.execute(
                    """INSERT INTO ingestion_audit_events
                    (event_id, tenant_id, session_id, asset_id, event_type, outcome, metadata_json)
                    VALUES (?, ?, ?, ?, 'ingestion.state_transition', 'succeeded', ?)""",
                    (str(uuid.uuid4()), tenant_id, session_id, updated_session.get("asset_id"),
                     self._dump({"from": expected_state, "to": updated_session["state"]})),
                )
            connection.commit()
        return updated_session

    def create_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        payload = self._dump(asset)
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    "INSERT INTO audio_assets (asset_id, tenant_id, payload_json) VALUES (?, ?, ?)",
                    (asset["asset_id"], asset["tenant_id"], payload),
                )
            except sqlite3.IntegrityError:
                row = connection.execute(
                    """SELECT payload_json FROM audio_assets
                    WHERE tenant_id = ? AND asset_id = ?""",
                    (asset["tenant_id"], asset["asset_id"]),
                ).fetchone()
                if row is None or row["payload_json"] != payload:
                    connection.rollback()
                    raise IngestionRepositoryConflict(
                        "asset identifier already exists with different content"
                    ) from None
                connection.commit()
                return json.loads(row["payload_json"])
            connection.commit()
        return asset

    def get_asset(self, tenant_id: str, asset_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as connection:
            row = connection.execute(
                """SELECT payload_json FROM audio_assets
                WHERE tenant_id = ? AND asset_id = ?""",
                (tenant_id, asset_id),
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def delete_asset(self, tenant_id: str, asset_id: str) -> bool:
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                "DELETE FROM audio_assets WHERE tenant_id = ? AND asset_id = ?",
                (tenant_id, asset_id),
            )
            connection.commit()
        return cursor.rowcount > 0

    def erasure_guard(self, tenant_id: str, session_id: str, asset_id: str | None = None) -> ContextManager[None]:
        # SQLite/local mode has no legal-hold registry; PostgreSQL production mode
        # supplies the tenant/session/asset advisory-lock implementation.
        return nullcontext()

    def has_active_legal_hold(self, tenant_id: str, session_id: str, asset_id: str | None = None) -> bool:
        return False

    def defer_erasure_for_legal_hold(self, tenant_id: str, erasure_id: str, worker_id: str, now: str) -> bool:
        return False

    def claim_session(
        self,
        tenant_id: str,
        session_id: str,
        worker_id: str,
        now: str,
        lease_expires_at: str,
    ) -> dict[str, Any] | None:
        """Atomically claim an active session when its prior lease is absent/expired."""
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT state, payload_json FROM ingestion_sessions
                WHERE tenant_id = ? AND session_id = ?""",
                (tenant_id, session_id),
            ).fetchone()
            if row is None or row["state"] in {"completed", "failed", "cancelled", "expired"}:
                connection.commit()
                return None

            session = json.loads(row["payload_json"])
            if session.get("tenant_id") != tenant_id:
                connection.rollback()
                raise IngestionRepositoryConflict("session payload tenant does not match repository scope")
            prior_lease = session.get("lease") or {}
            prior_expiry = prior_lease.get("expires_at")
            prior_owner = prior_lease.get("owner_id")
            if prior_expiry and prior_expiry > now and prior_owner != worker_id:
                connection.commit()
                return None

            session["lease"] = {
                "owner_id": worker_id,
                "expires_at": lease_expires_at,
                "heartbeat_at": now,
                "attempt": int(prior_lease.get("attempt", 0)) + 1,
            }
            session["updated_at"] = now
            cursor = connection.execute(
                """UPDATE ingestion_sessions SET payload_json = ?
                WHERE tenant_id = ? AND session_id = ? AND state = ?""",
                (self._dump(session), tenant_id, session_id, row["state"]),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return None
            connection.commit()
            return session

    def list_recoverable_sessions(
        self,
        now: str,
        limit: int = 100,
        tenant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        states = ("created", "receiving", "finalizing", "queued", "processing")
        placeholders = ",".join("?" for _ in states)
        tenant_clause = " AND tenant_id = ?" if tenant_id is not None else ""
        parameters: tuple[Any, ...] = (*states, now, limit)
        if tenant_id is not None:
            parameters = (*states, tenant_id, now, limit)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"""SELECT payload_json FROM ingestion_sessions
                WHERE state IN ({placeholders}){tenant_clause}
                  AND (
                    state <> 'created'
                    OR (
                        CAST(COALESCE(json_extract(payload_json, '$.upload.received_size_bytes'), 0) AS INTEGER) > 0
                        AND CAST(json_extract(payload_json, '$.upload.received_size_bytes') AS INTEGER)
                            = CAST(json_extract(payload_json, '$.upload.expected_size_bytes') AS INTEGER)
                    )
                  )
                  AND (json_extract(payload_json, '$.lease.expires_at') IS NULL
                       OR json_extract(payload_json, '$.lease.expires_at') <= ?)
                ORDER BY json_extract(payload_json, '$.updated_at') ASC LIMIT ?""",
                parameters,
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def list_expired_sessions(
        self, now: str, limit: int = 100, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        tenant_clause = " AND tenant_id = ?" if tenant_id is not None else ""
        parameters: tuple[Any, ...] = (now, now, limit)
        if tenant_id is not None:
            parameters = (now, now, tenant_id, limit)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"""SELECT payload_json FROM ingestion_sessions
                WHERE state IN ('created', 'receiving')
                  AND json_extract(payload_json, '$.expires_at') <= ?
                  AND COALESCE(json_extract(payload_json, '$.lease.expires_at'), '') <= ?
                  AND json_extract(payload_json, '$.staging_cleanup_completed_at') IS NULL
                  {tenant_clause}
                ORDER BY json_extract(payload_json, '$.updated_at') ASC LIMIT ?""",
                parameters,
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def list_sessions_by_state(
        self,
        state: str,
        limit: int = 100,
        tenant_id: str | None = None,
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        tenant_clause = " AND tenant_id = ?" if tenant_id is not None else ""
        parameters: tuple[Any, ...] = (state, limit)
        if tenant_id is not None:
            parameters = (state, tenant_id, limit)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"""SELECT payload_json FROM ingestion_sessions
                WHERE state = ?{tenant_clause}
                  AND json_extract(payload_json, '$.staging_cleanup_completed_at') IS NULL
                ORDER BY json_extract(payload_json, '$.updated_at') ASC LIMIT ?""",
                parameters,
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def record_audit_event(
        self, tenant_id: str, session_id: str | None, asset_id: str | None,
        event_type: str, outcome: str, error_code: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        import uuid
        with closing(self._connect()) as connection:
            connection.execute(
                """INSERT INTO ingestion_audit_events
                (event_id, tenant_id, session_id, asset_id, event_type, outcome, error_code, metadata_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), tenant_id, session_id, asset_id, event_type, outcome,
                 error_code, self._dump(metadata or {})),
            )
            connection.commit()

    def list_expired_assets(
        self, now: str, limit: int = 100, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        tenant_clause = " AND tenant_id = ?" if tenant_id is not None else ""
        parameters: tuple[Any, ...] = (now, limit)
        if tenant_id is not None:
            parameters = (now, tenant_id, limit)
        with closing(self._connect()) as connection:
            rows = connection.execute(
                f"""SELECT payload_json FROM audio_assets
                WHERE json_extract(payload_json, '$.retention_expires_at') <= ?{tenant_clause}
                ORDER BY json_extract(payload_json, '$.retention_expires_at') ASC LIMIT ?""",
                parameters,
            ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def claim_pending_erasures(
        self, tenant_id: str, worker_id: str, now: str, lease_expires_at: str, limit: int = 100
    ) -> list[dict[str, Any]]:
        if limit < 1:
            raise ValueError("limit must be greater than zero")
        with closing(self._connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """SELECT * FROM ingestion_erasures
                WHERE tenant_id = ? AND (
                    (state = 'accepted' AND available_at <= ?)
                    OR (state = 'processing' AND lease_expires_at <= ?)
                )
                ORDER BY requested_at ASC LIMIT ?""",
                (tenant_id, now, now, limit),
            ).fetchall()
            claimed = []
            for row in rows:
                cursor = connection.execute(
                    """UPDATE ingestion_erasures
                    SET state='processing', attempts=attempts+1, lease_owner=?,
                        lease_expires_at=?, updated_at=?
                    WHERE tenant_id=? AND erasure_id=? AND (
                        (state='accepted' AND available_at<=?)
                        OR (state='processing' AND lease_expires_at<=?)
                    )""",
                    (worker_id, lease_expires_at, now, tenant_id, row["erasure_id"], now, now),
                )
                if cursor.rowcount == 1:
                    item = dict(row)
                    item["state"] = "processing"
                    item["attempts"] = int(row["attempts"]) + 1
                    item["lease_owner"] = worker_id
                    item["lease_expires_at"] = lease_expires_at
                    claimed.append(item)
            connection.commit()
        return claimed

    def finish_erasure(
        self, tenant_id: str, erasure_id: str, worker_id: str, *,
        completed: bool, terminal: bool = False,
        error_code: str | None, now: str, retry_at: str,
    ) -> bool:
        with closing(self._connect()) as connection:
            if completed:
                cursor = connection.execute(
                    """UPDATE ingestion_erasures
                    SET state='completed', lease_owner=NULL, lease_expires_at=NULL,
                        last_error_code=NULL, completed_at=?, updated_at=?
                    WHERE tenant_id=? AND erasure_id=? AND state='processing' AND lease_owner=?""",
                    (now, now, tenant_id, erasure_id, worker_id),
                )
            else:
                cursor = connection.execute(
                    """UPDATE ingestion_erasures
                    SET state=?, lease_owner=NULL, lease_expires_at=NULL,
                        last_error_code=?, available_at=?, updated_at=?
                    WHERE tenant_id=? AND erasure_id=? AND state='processing' AND lease_owner=?""",
                    ("failed" if terminal else "accepted", error_code or "ERASURE_CLEANUP_FAILED", retry_at, now, tenant_id, erasure_id, worker_id),
                )
            connection.commit()
        return cursor.rowcount == 1

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = FULL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS ingestion_sessions (
                    session_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    state TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    UNIQUE (tenant_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_ingestion_sessions_tenant_state
                    ON ingestion_sessions (tenant_id, state);
                CREATE TABLE IF NOT EXISTS audio_assets (
                    asset_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    UNIQUE (tenant_id, asset_id)
                );
                CREATE TABLE IF NOT EXISTS ingestion_erasures (
                    erasure_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    asset_id TEXT,
                    idempotency_key TEXT NOT NULL,
                    state TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    lease_owner TEXT,
                    lease_expires_at TEXT,
                    last_error_code TEXT,
                    requested_at TEXT NOT NULL,
                    available_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT,
                    UNIQUE (tenant_id, session_id),
                    UNIQUE (tenant_id, idempotency_key)
                );
                CREATE INDEX IF NOT EXISTS idx_ingestion_erasures_claim
                    ON ingestion_erasures (tenant_id, state, available_at, requested_at);
                CREATE TABLE IF NOT EXISTS ingestion_audit_events (
                    event_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    session_id TEXT,
                    asset_id TEXT,
                    event_type TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    error_code TEXT,
                    metadata_json TEXT NOT NULL,
                    occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

    @staticmethod
    def _dump(value: dict[str, Any]) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

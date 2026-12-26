"""Tenant-isolated PostgreSQL journal for streaming session cursors and events.

Audio bytes are deliberately not persisted here. The runtime keeps them only in
its bounded ingress buffer. A new process detects a foreign instance lease,
appends one stable STREAM_RUNTIME_RESTARTED terminal event, and replays the
immutable event suffix from the durable cursor.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from types import MappingProxyType
from typing import Any, Iterator
from uuid import UUID, uuid4

from .protocol import (
    ChunkEnvelope,
    ResumeCursor,
    StreamEvent,
    StreamingProtocolError,
    StreamingSession,
    StreamingSessionLimitExceeded,
    StreamingSessionNotFound,
)


_TERMINAL_STATES = ("completed", "cancelled", "expired", "failed")
_TERMINAL_EVENTS = {
    "session.completed": "completed",
    "session.cancelled": "cancelled",
    "session.expired": "expired",
    "session.failed": "failed",
}


class PostgresStreamingSessionStore:
    """Persist bounded session metadata and immutable event history under RLS."""

    def __init__(
        self,
        dsn: str,
        *,
        instance_id: str | None = None,
        max_concurrent_sessions_per_tenant: int = 4,
        max_retained_sessions_per_tenant: int = 100,
    ) -> None:
        if not isinstance(dsn, str) or not dsn.strip():
            raise StreamingProtocolError("PostgreSQL DSN is required")
        if (
            isinstance(max_concurrent_sessions_per_tenant, bool)
            or not isinstance(max_concurrent_sessions_per_tenant, int)
            or not 1 <= max_concurrent_sessions_per_tenant <= 100
        ):
            raise StreamingProtocolError("tenant concurrency limit must be between 1 and 100")
        if (
            isinstance(max_retained_sessions_per_tenant, bool)
            or not isinstance(max_retained_sessions_per_tenant, int)
            or not max_concurrent_sessions_per_tenant <= max_retained_sessions_per_tenant <= 1_000
        ):
            raise StreamingProtocolError("tenant retention limit must be between concurrency and 1000")
        try:
            self.instance_id = str(UUID(instance_id)) if instance_id else str(uuid4())
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError("runtime instance_id must be a UUID") from None
        self._dsn = dsn
        self.max_concurrent_sessions_per_tenant = max_concurrent_sessions_per_tenant
        self.max_retained_sessions_per_tenant = max_retained_sessions_per_tenant

    @staticmethod
    def _tenant(tenant_id: str) -> str:
        try:
            return str(UUID(tenant_id))
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError("tenant_id must be a UUID") from None

    @contextmanager
    def _tenant_connection(self, tenant_id: str) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        tenant = self._tenant(tenant_id)
        with psycopg.connect(self._dsn, row_factory=dict_row) as connection:
            connection.execute(
                "SELECT set_config('voxpipe.tenant_id', %s::text, true)",
                (tenant,),
            )
            yield connection

    @staticmethod
    def _limits_dict(session: StreamingSession) -> dict[str, int]:
        limits = session.limits
        return {
            "max_chunk_bytes": limits.max_chunk_bytes,
            "max_chunk_duration_ms": limits.max_chunk_duration_ms,
            "max_session_duration_ms": limits.max_session_duration_ms,
            "max_concurrent_sessions": limits.max_concurrent_sessions,
            "max_chunks_per_session": limits.max_chunks_per_session,
            "max_events_per_session": limits.max_events_per_session,
        }

    def create_session(self, tenant_id: str, session: StreamingSession) -> None:
        if not isinstance(session, StreamingSession):
            raise StreamingProtocolError("session must be a StreamingSession")
        tenant = self._tenant(tenant_id)
        limits = self._limits_dict(session)
        with self._tenant_connection(tenant) as connection:
            with connection.transaction():
                connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (tenant,),
                )
                existing = connection.execute(
                    "SELECT session_id FROM streaming_sessions WHERE tenant_id=%s::uuid AND session_id=%s::uuid",
                    (tenant, session.session_id),
                ).fetchone()
                if existing:
                    raise StreamingProtocolError("streaming session already exists")
                active = connection.execute(
                    """
                    SELECT count(*) AS count
                    FROM streaming_sessions
                    WHERE tenant_id=%s::uuid
                      AND state IN ('created', 'active')
                      AND expires_at_ms > %s
                    """,
                    (tenant, session.created_at_ms),
                ).fetchone()["count"]
                tenant_limit = min(
                    self.max_concurrent_sessions_per_tenant,
                    session.limits.max_concurrent_sessions,
                )
                if active >= tenant_limit:
                    raise StreamingSessionLimitExceeded(
                        "tenant concurrent streaming session limit reached"
                    )
                retained = connection.execute(
                    "SELECT count(*) AS count FROM streaming_sessions WHERE tenant_id=%s::uuid",
                    (tenant,),
                ).fetchone()["count"]
                excess = retained - self.max_retained_sessions_per_tenant + 1
                if excess > 0:
                    connection.execute(
                        """
                        DELETE FROM streaming_sessions
                        WHERE tenant_id=%s::uuid
                          AND session_id IN (
                            SELECT session_id
                            FROM streaming_sessions
                            WHERE tenant_id=%s::uuid AND state = ANY(%s)
                            ORDER BY updated_at ASC, session_id ASC
                            LIMIT %s
                          )
                        """,
                        (tenant, tenant, list(_TERMINAL_STATES), excess),
                    )
                    retained = connection.execute(
                        "SELECT count(*) AS count FROM streaming_sessions WHERE tenant_id=%s::uuid",
                        (tenant,),
                    ).fetchone()["count"]
                    if retained >= self.max_retained_sessions_per_tenant:
                        raise StreamingSessionLimitExceeded(
                            "tenant retained streaming session limit reached"
                        )
                connection.execute(
                    """
                    INSERT INTO streaming_sessions (
                        tenant_id, session_id, protocol_version, state,
                        created_at_ms, expires_at_ms, limits, owner_instance_id
                    ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb, %s::uuid)
                    """,
                    (
                        tenant, session.session_id, session.protocol_version, session.state.value,
                        session.created_at_ms, session.expires_at_ms,
                        json.dumps(limits, separators=(",", ":"), sort_keys=True),
                        self.instance_id,
                    ),
                )

    def persist_chunk(self, tenant_id: str, chunk: ChunkEnvelope, *, now_ms: int) -> str:
        if not isinstance(chunk, ChunkEnvelope):
            raise StreamingProtocolError("chunk must be a ChunkEnvelope")
        tenant = self._tenant(tenant_id)
        with self._tenant_connection(tenant) as connection:
            with connection.transaction():
                row = connection.execute(
                    """
                    SELECT state, expires_at_ms, limits, next_chunk_sequence,
                           last_chunk_end_ms, owner_instance_id
                    FROM streaming_sessions
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid
                    FOR UPDATE
                    """,
                    (tenant, chunk.session_id),
                ).fetchone()
                if row is None:
                    raise StreamingSessionNotFound("streaming session was not found for this tenant")
                if str(row["owner_instance_id"]) != self.instance_id:
                    raise StreamingProtocolError("streaming session belongs to another runtime instance")
                if row["state"] not in {"created", "active"} or now_ms >= row["expires_at_ms"]:
                    raise StreamingProtocolError("streaming session is not live")
                limits = row["limits"]
                if chunk.byte_length > limits["max_chunk_bytes"] or chunk.duration_ms > limits["max_chunk_duration_ms"]:
                    raise StreamingProtocolError("chunk exceeds negotiated session limits")
                existing = connection.execute(
                    """
                    SELECT chunk_id, start_ms, duration_ms, byte_length, payload_sha256, content_type
                    FROM streaming_chunks
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid AND chunk_sequence=%s
                    """,
                    (tenant, chunk.session_id, chunk.sequence),
                ).fetchone()
                if existing is not None:
                    same = (
                        str(existing["chunk_id"]) == chunk.chunk_id
                        and existing["start_ms"] == chunk.start_ms
                        and existing["duration_ms"] == chunk.duration_ms
                        and existing["byte_length"] == chunk.byte_length
                        and existing["payload_sha256"] == chunk.payload_sha256
                        and existing["content_type"] == chunk.content_type
                    )
                    if same:
                        return "duplicate"
                    raise StreamingProtocolError("chunk sequence was already used by a different envelope")
                reused = connection.execute(
                    """
                    SELECT 1 FROM streaming_chunks
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid AND chunk_id=%s::uuid
                    """,
                    (tenant, chunk.session_id, chunk.chunk_id),
                ).fetchone()
                if reused:
                    raise StreamingProtocolError("chunk_id was already used by another sequence")
                if chunk.sequence != row["next_chunk_sequence"]:
                    raise StreamingProtocolError("chunk sequence is out of order")
                if chunk.sequence >= limits["max_chunks_per_session"]:
                    raise StreamingProtocolError("session chunk count limit reached")
                if chunk.start_ms < row["last_chunk_end_ms"]:
                    raise StreamingProtocolError("chunk timestamps overlap or move backwards")
                connection.execute(
                    """
                    INSERT INTO streaming_chunks (
                        tenant_id, session_id, chunk_sequence, chunk_id,
                        start_ms, duration_ms, byte_length, payload_sha256, content_type
                    ) VALUES (%s::uuid, %s::uuid, %s, %s::uuid, %s, %s, %s, %s, %s)
                    """,
                    (
                        tenant, chunk.session_id, chunk.sequence, chunk.chunk_id,
                        chunk.start_ms, chunk.duration_ms, chunk.byte_length, chunk.payload_sha256, chunk.content_type,
                    ),
                )
                connection.execute(
                    """
                    UPDATE streaming_sessions
                    SET state='active', next_chunk_sequence=next_chunk_sequence+1,
                        last_chunk_end_ms=%s, chunk_count=chunk_count+1, updated_at=now()
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid
                    """,
                    (chunk.start_ms + chunk.duration_ms, tenant, chunk.session_id),
                )
        return "accepted"

    def persist_event(self, tenant_id: str, event: StreamEvent) -> str:
        if not isinstance(event, StreamEvent):
            raise StreamingProtocolError("event must be a StreamEvent")
        if event.protocol_version != "1.0.0":
            raise StreamingProtocolError("event protocol version is unsupported")
        tenant = self._tenant(tenant_id)
        if event.event_id != f"{event.session_id}:{event.event_sequence}":
            raise StreamingProtocolError("event_id does not match the durable session sequence")
        payload = dict(event.payload)
        payload_json = json.dumps(payload, separators=(",", ":"), sort_keys=True)
        with self._tenant_connection(tenant) as connection:
            with connection.transaction():
                row = connection.execute(
                    """
                    SELECT state, limits, last_event_sequence, transcript_revision,
                           owner_instance_id
                    FROM streaming_sessions
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid
                    FOR UPDATE
                    """,
                    (tenant, event.session_id),
                ).fetchone()
                if row is None:
                    raise StreamingSessionNotFound("streaming session was not found for this tenant")
                if str(row["owner_instance_id"]) != self.instance_id:
                    raise StreamingProtocolError("streaming session belongs to another runtime instance")
                if row["state"] in _TERMINAL_STATES and event.event_type not in _TERMINAL_EVENTS:
                    raise StreamingProtocolError("no transcript events may follow a terminal session event")
                existing = connection.execute(
                    """
                    SELECT event_id, event_type, payload
                    FROM streaming_events
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid AND event_sequence=%s
                    """,
                    (tenant, event.session_id, event.event_sequence),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["event_id"] == event.event_id
                        and existing["event_type"] == event.event_type
                        and existing["payload"] == payload
                    ):
                        return "duplicate"
                    raise StreamingProtocolError("event sequence was already used by a different event")
                if event.event_sequence != row["last_event_sequence"] + 1:
                    raise StreamingProtocolError("event sequence is out of order")
                if event.event_sequence > row["limits"]["max_events_per_session"]:
                    raise StreamingProtocolError("session event limit reached")
                state = _TERMINAL_EVENTS.get(event.event_type, row["state"])
                revision = row["transcript_revision"]
                if event.event_type == "transcript.final":
                    revision = payload["transcript_revision"]
                elif event.event_type == "session.completed":
                    revision = payload.get("transcript_revision", revision)
                connection.execute(
                    """
                    INSERT INTO streaming_events (
                        tenant_id, session_id, event_sequence, event_id, event_type, protocol_version, payload
                    ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb)
                    """,
                    (tenant, event.session_id, event.event_sequence, event.event_id,
                     event.event_type, event.protocol_version, payload_json),
                )
                connection.execute(
                    """
                    UPDATE streaming_sessions
                    SET state=%s, last_event_sequence=%s, event_count=event_count+1,
                        transcript_revision=%s, updated_at=now()
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid
                    """,
                    (state, event.event_sequence, revision, tenant, event.session_id),
                )
        return "accepted"

    def reconnect(
        self,
        tenant_id: str,
        session_id: str,
        cursor: int | ResumeCursor,
        *,
        now_ms: int,
    ) -> tuple[tuple[StreamEvent, ...], ResumeCursor]:
        tenant = self._tenant(tenant_id)
        try:
            canonical_session = str(UUID(session_id))
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError("session_id must be a UUID") from None
        cursor_sequence = cursor.last_event_sequence if isinstance(cursor, ResumeCursor) else cursor
        if isinstance(cursor_sequence, bool) or not isinstance(cursor_sequence, int) or cursor_sequence < 0:
            raise StreamingProtocolError("event cursor must be a non-negative integer")
        with self._tenant_connection(tenant) as connection:
            with connection.transaction():
                row = connection.execute(
                    """
                    SELECT state, expires_at_ms, limits, next_chunk_sequence,
                           last_event_sequence, transcript_revision, owner_instance_id
                    FROM streaming_sessions
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid
                    FOR UPDATE
                    """,
                    (tenant, canonical_session),
                ).fetchone()
                if row is None:
                    raise StreamingSessionNotFound("streaming session was not found for this tenant")
                state = row["state"]
                if state in {"created", "active"} and str(row["owner_instance_id"]) != self.instance_id:
                    if now_ms >= row["expires_at_ms"]:
                        event_type, state, payload = "session.expired", "expired", {}
                    else:
                        event_type, state, payload = (
                            "session.failed", "failed", {"error_code": "STREAM_RUNTIME_RESTARTED"},
                        )
                    sequence = row["last_event_sequence"] + 1
                    if sequence > row["limits"]["max_events_per_session"]:
                        raise StreamingProtocolError("no event capacity remains for a restart terminal event")
                    event_id = f"{canonical_session}:{sequence}"
                    connection.execute(
                        """
                        INSERT INTO streaming_events (
                            tenant_id, session_id, event_sequence, event_id, event_type, protocol_version, payload
                        ) VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s::jsonb)
                        """,
                        (
                            tenant, canonical_session, sequence, event_id, event_type, "1.0.0",
                            json.dumps(payload, separators=(",", ":"), sort_keys=True),
                        ),
                    )
                    connection.execute(
                        """
                        UPDATE streaming_sessions
                        SET state=%s, last_event_sequence=%s, event_count=event_count+1, updated_at=now()
                        WHERE tenant_id=%s::uuid AND session_id=%s::uuid
                        """,
                        (state, sequence, tenant, canonical_session),
                    )
                    row["state"] = state
                    row["last_event_sequence"] = sequence
                if cursor_sequence > row["last_event_sequence"]:
                    raise StreamingProtocolError("event cursor is ahead of the durable session history")
                if isinstance(cursor, ResumeCursor):
                    if any(
                        isinstance(value, bool) or not isinstance(value, int) or value < 0
                        for value in (
                            cursor.next_chunk_sequence,
                            cursor.last_event_sequence,
                            cursor.transcript_revision,
                        )
                    ):
                        raise StreamingProtocolError("resume cursor fields must be non-negative integers")
                    if (
                        cursor.next_chunk_sequence > row["next_chunk_sequence"]
                        or cursor.transcript_revision > row["transcript_revision"]
                    ):
                        raise StreamingProtocolError("resume cursor is ahead of the durable session state")
                records = connection.execute(
                    """
                    SELECT event_id, session_id, event_sequence, event_type, protocol_version, payload
                    FROM streaming_events
                    WHERE tenant_id=%s::uuid AND session_id=%s::uuid AND event_sequence>%s
                    ORDER BY event_sequence ASC
                    """,
                    (tenant, canonical_session, cursor_sequence),
                ).fetchall()
                events = tuple(
                    StreamEvent(
                        event_id=record["event_id"],
                        session_id=str(record["session_id"]),
                        event_sequence=record["event_sequence"],
                        event_type=record["event_type"],
                        protocol_version=record["protocol_version"],
                        payload=MappingProxyType(dict(record["payload"])),
                    )
                    for record in records
                )
                resume = ResumeCursor(
                    next_chunk_sequence=row["next_chunk_sequence"],
                    last_event_sequence=row["last_event_sequence"],
                    transcript_revision=row["transcript_revision"],
                )
        return events, resume

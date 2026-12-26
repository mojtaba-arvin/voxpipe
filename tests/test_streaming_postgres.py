"""PostgreSQL integration tests for durable streaming cursors and tenant isolation."""
from __future__ import annotations

import hashlib
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from voxpipe.ingestion import apply_migrations
from voxpipe.streaming import (
    ChunkEnvelope,
    PostgresStreamingSessionStore,
    ResumeCursor,
    StreamingLimits,
    StreamingProtocolError,
    StreamingSession,
    StreamingSessionLimitExceeded,
    StreamingSessionNotFound,
)

ADMIN_DSN = os.environ.get("VOXPIPE_TEST_POSTGRES_ADMIN_DSN")
APP_DSN = os.environ.get(
    "VOXPIPE_TEST_POSTGRES_APP_DSN",
    "postgresql://voxpipe_app:voxpipe_app@localhost:5432/voxpipe_test",
)


@unittest.skipUnless(ADMIN_DSN, "PostgreSQL integration DSN is not configured")
class PostgresStreamingSessionStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import psycopg

        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            role = connection.execute(
                "SELECT 1 FROM pg_roles WHERE rolname='voxpipe_app'"
            ).fetchone()
            if role is None:
                connection.execute(
                    "CREATE ROLE voxpipe_app LOGIN PASSWORD 'voxpipe_app' NOSUPERUSER NOBYPASSRLS"
                )
            else:
                connection.execute(
                    "ALTER ROLE voxpipe_app WITH LOGIN PASSWORD 'voxpipe_app' NOSUPERUSER NOBYPASSRLS"
                )
        apply_migrations(ADMIN_DSN)
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute("GRANT USAGE ON SCHEMA public TO voxpipe_app")
            connection.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_sessions, streaming_chunks, streaming_events TO voxpipe_app"
            )

    def setUp(self) -> None:
        import psycopg

        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                "TRUNCATE TABLE streaming_events, streaming_chunks, streaming_sessions"
            )

    @staticmethod
    def new_session(*, max_concurrent: int = 2) -> StreamingSession:
        now_ms = 1_000_000
        return StreamingSession(
            session_id=str(uuid4()),
            created_at_ms=now_ms,
            expires_at_ms=now_ms + 60_000,
            limits=StreamingLimits(
                max_session_duration_ms=60_000,
                max_concurrent_sessions=max_concurrent,
                max_chunks_per_session=20,
                max_events_per_session=20,
            ),
        )

    @staticmethod
    def new_chunk(session: StreamingSession, *, sequence: int = 0, payload: bytes = b"data") -> ChunkEnvelope:
        return ChunkEnvelope(
            session_id=session.session_id,
            chunk_id=str(uuid4()),
            sequence=sequence,
            start_ms=sequence * 1_000,
            duration_ms=1_000,
            byte_length=len(payload),
            payload_sha256=hashlib.sha256(payload).hexdigest(),
        )

    def test_event_replay_survives_runtime_restart_and_is_idempotent(self) -> None:
        tenant_id = str(uuid4())
        first_instance = PostgresStreamingSessionStore(APP_DSN, instance_id=str(uuid4()))
        session = self.new_session()
        first_instance.create_session(tenant_id, session)
        chunk = self.new_chunk(session)
        self.assertEqual(
            first_instance.persist_chunk(tenant_id, chunk, now_ms=session.created_at_ms + 1),
            "accepted",
        )
        self.assertEqual(
            first_instance.persist_chunk(tenant_id, chunk, now_ms=session.created_at_ms + 1),
            "duplicate",
        )
        session.accept_chunk(chunk, now_ms=session.created_at_ms + 1)
        partial = session.partial_hypothesis(
            text="durable partial", source_sequence=0, now_ms=session.created_at_ms + 2,
        )
        self.assertEqual(first_instance.persist_event(tenant_id, partial), "accepted")

        restarted = PostgresStreamingSessionStore(APP_DSN, instance_id=str(uuid4()))
        cursor = ResumeCursor(next_chunk_sequence=1, last_event_sequence=1, transcript_revision=0)
        events, resume = restarted.reconnect(
            tenant_id, session.session_id, cursor, now_ms=session.created_at_ms + 3,
        )
        self.assertEqual([event.event_type for event in events], ["session.failed"])
        self.assertEqual(events[0].payload["error_code"], "STREAM_RUNTIME_RESTARTED")
        self.assertEqual(resume.next_chunk_sequence, 1)
        self.assertEqual(resume.last_event_sequence, 2)

        repeated, repeated_cursor = restarted.reconnect(
            tenant_id, session.session_id, cursor, now_ms=session.created_at_ms + 4,
        )
        self.assertEqual(repeated, events)
        self.assertEqual(repeated_cursor, resume)

    def test_chunk_sequence_conflict_is_rejected(self) -> None:
        tenant_id = str(uuid4())
        store = PostgresStreamingSessionStore(APP_DSN)
        session = self.new_session()
        store.create_session(tenant_id, session)
        chunk = self.new_chunk(session)
        store.persist_chunk(tenant_id, chunk, now_ms=session.created_at_ms + 1)
        conflicting = ChunkEnvelope(
            session_id=session.session_id,
            chunk_id=str(uuid4()),
            sequence=0,
            start_ms=0,
            duration_ms=1_000,
            byte_length=4,
            payload_sha256=hashlib.sha256(b"evil").hexdigest(),
        )
        with self.assertRaises(StreamingProtocolError):
            store.persist_chunk(tenant_id, conflicting, now_ms=session.created_at_ms + 2)

    def test_tenant_rls_prevents_cross_tenant_event_replay(self) -> None:
        owner = str(uuid4())
        other = str(uuid4())
        store = PostgresStreamingSessionStore(APP_DSN)
        session = self.new_session()
        store.create_session(owner, session)
        with self.assertRaises(StreamingSessionNotFound):
            store.reconnect(other, session.session_id, 0, now_ms=session.created_at_ms + 1)

    def test_database_lock_enforces_concurrent_session_limit(self) -> None:
        tenant_id = str(uuid4())
        store = PostgresStreamingSessionStore(
            APP_DSN,
            max_concurrent_sessions_per_tenant=1,
            max_retained_sessions_per_tenant=4,
        )

        def create_one() -> str:
            session = self.new_session(max_concurrent=1)
            try:
                store.create_session(tenant_id, session)
                return "accepted"
            except StreamingSessionLimitExceeded:
                return "limited"

        with ThreadPoolExecutor(max_workers=4) as executor:
            outcomes = list(executor.map(lambda _: create_one(), range(4)))
        self.assertEqual(outcomes.count("accepted"), 1)
        self.assertEqual(outcomes.count("limited"), 3)


if __name__ == "__main__":
    unittest.main()

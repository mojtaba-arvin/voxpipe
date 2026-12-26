"""PostgreSQL repository and migration integration tests.

These tests run against the disposable PostgreSQL service in GitHub Actions.
Local runs skip unless VOXPIPE_TEST_POSTGRES_ADMIN_DSN is configured.
"""

from __future__ import annotations

import psycopg

import copy
import io
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from voxpipe.ingestion import (
    IngestionOrphanReconciler,
    IngestionRepositoryConflict,
    JobLeaseLost,
    PostgresIngestionJobQueue,
    PostgresIngestionRepository,
    WorkerHeartbeatMissing,
    apply_migrations,
)
from voxpipe.ingestion.postgres import sanitize_audit_error_code, sanitize_audit_metadata
from voxpipe.storage import LocalFilesystemObjectStore, ObjectNotFoundError
from voxpipe.workflows import PostgresWorkflowRepository, WorkflowCapacityExceeded, WorkflowStepSpec
from scripts.benchmark_capacity import DEFAULT_MANIFEST, load_manifest, run_benchmark


ADMIN_DSN = os.environ.get("VOXPIPE_TEST_POSTGRES_ADMIN_DSN")
APP_DSN = os.environ.get(
    "VOXPIPE_TEST_POSTGRES_APP_DSN",
    "postgresql://voxpipe_app:voxpipe_app@localhost:5432/voxpipe_test",
  )



class AuditMetadataRedactionTests(unittest.TestCase):
    def test_only_allowlisted_non_sensitive_metadata_is_persistable(self) -> None:
        self.assertEqual(
            sanitize_audit_metadata({
                "from": "receiving",
                "to": "cancelled",
                "staging_deleted": True,
                "object_deleted": True,
                "access_token": "secret",
                "authorization": "Bearer secret",
                "transcript": "private text",
                "audio": "private bytes",
                "storage_path": "/private/path",
                "nested": {"token": "secret"},
            }),
            {
                "from": "receiving",
                "to": "cancelled",
                "staging_deleted": True,
                "object_deleted": True,
            },
        )

    def test_error_code_must_be_a_bounded_machine_code(self) -> None:
        self.assertEqual(sanitize_audit_error_code("INGESTION_CLEANUP_FAILED"), "INGESTION_CLEANUP_FAILED")
        self.assertEqual(sanitize_audit_error_code("token=secret"), "AUDIT_ERROR_REDACTED")
        self.assertIsNone(sanitize_audit_error_code(None))


@unittest.skipUnless(ADMIN_DSN, "PostgreSQL integration DSN is not configured")
class PostgresIngestionRepositoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import psycopg

        cls.admin_dsn = ADMIN_DSN
        cls.app_dsn = APP_DSN
        cls.migrations_dir = Path(__file__).resolve().parents[1] / "migrations" / "postgres"

        with psycopg.connect(cls.admin_dsn, autocommit=True) as connection:
            connection.execute("DROP TABLE IF EXISTS streaming_events CASCADE")
            connection.execute("DROP TABLE IF EXISTS streaming_chunks CASCADE")
            connection.execute("DROP TABLE IF EXISTS streaming_sessions CASCADE")
            connection.execute("DROP TABLE IF EXISTS webhook_subscriptions CASCADE")
            connection.execute("DROP TABLE IF EXISTS ingestion_worker_heartbeats CASCADE")
            connection.execute("DROP TABLE IF EXISTS workflow_steps CASCADE")
            connection.execute("DROP TABLE IF EXISTS provider_circuit_breakers CASCADE")
            connection.execute("DROP TABLE IF EXISTS workflow_runs CASCADE")
            connection.execute("DROP TABLE IF EXISTS transcript_words CASCADE")
            connection.execute("DROP TABLE IF EXISTS transcript_segments CASCADE")
            connection.execute("DROP TABLE IF EXISTS transcript_speakers CASCADE")
            connection.execute("DROP TABLE IF EXISTS transcript_segment_embeddings CASCADE")
            connection.execute("DROP TABLE IF EXISTS transcripts CASCADE")
            connection.execute("DROP TABLE IF EXISTS ingestion_jobs CASCADE")
            connection.execute("DROP TABLE IF EXISTS ingestion_upload_leases CASCADE")
            connection.execute("DROP TABLE IF EXISTS legal_hold_events CASCADE")
            connection.execute("DROP TABLE IF EXISTS legal_holds CASCADE")
            connection.execute("DROP TABLE IF EXISTS ingestion_erasures CASCADE")
            connection.execute("DROP TABLE IF EXISTS ingestion_audit_events CASCADE")
            connection.execute("DROP TABLE IF EXISTS audio_assets CASCADE")
            connection.execute("DROP TABLE IF EXISTS ingestion_sessions CASCADE")
            connection.execute("DROP TABLE IF EXISTS voxpipe_schema_migrations CASCADE")
            role = connection.execute(
                "SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app'"
            ).fetchone()
            if role is None:
                connection.execute(
                    "CREATE ROLE voxpipe_app LOGIN PASSWORD 'voxpipe_app' NOSUPERUSER NOBYPASSRLS"
                )
            else:
                connection.execute(
                    "ALTER ROLE voxpipe_app WITH LOGIN PASSWORD 'voxpipe_app' NOSUPERUSER NOBYPASSRLS"
                )

        # Exercise a real upgrade path: v1 first, then v2 from the repository.
        with tempfile.TemporaryDirectory() as temporary:
            version_one = Path(temporary) / "migrations"
            version_one.mkdir()
            shutil.copy2(
                cls.migrations_dir / "0001_create_ingestion_tables.sql",
                version_one / "0001_create_ingestion_tables.sql",
            )
            cls.initial_versions = apply_migrations(cls.admin_dsn, version_one)
        cls.upgrade_versions = apply_migrations(cls.admin_dsn, cls.migrations_dir)
        cls.noop_versions = apply_migrations(cls.admin_dsn, cls.migrations_dir)

        with psycopg.connect(cls.admin_dsn, autocommit=True) as connection:
            connection.execute("GRANT USAGE ON SCHEMA public TO voxpipe_app")
            connection.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_sessions, streaming_chunks, streaming_events, ingestion_sessions, audio_assets, ingestion_jobs, ingestion_upload_leases, ingestion_audit_events, ingestion_erasures, ingestion_worker_heartbeats TO voxpipe_app"
            )
            connection.execute(
                "GRANT SELECT, INSERT, DELETE ON transcripts, transcript_speakers, transcript_segments, transcript_words TO voxpipe_app"
            )
            connection.execute("GRANT SELECT, INSERT, DELETE ON structured_extractions TO voxpipe_app")
            connection.execute(
                "GRANT SELECT, INSERT, UPDATE ON workflow_runs, workflow_steps TO voxpipe_app"
            )
            connection.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON transcript_segment_embeddings TO voxpipe_app"
            )
            connection.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON provider_circuit_breakers TO voxpipe_app"
            )

        cls.repository = PostgresIngestionRepository(cls.app_dsn)
        cls.queue = PostgresIngestionJobQueue(cls.app_dsn)

    def setUp(self) -> None:
        import psycopg

        with psycopg.connect(self.admin_dsn) as connection:
            connection.execute("TRUNCATE TABLE streaming_events, streaming_chunks, streaming_sessions, webhook_delivery_attempts, webhook_deliveries, webhook_subscriptions, legal_hold_events, legal_holds, ingestion_worker_heartbeats, provider_circuit_breakers, workflow_steps, workflow_runs, transcript_segment_embeddings, retrieval_index_generation_segments, retrieval_index_active_generations, retrieval_index_generations, structured_extractions, transcript_words, transcript_segments, transcript_speakers, transcripts, ingestion_erasures, ingestion_audit_events, ingestion_upload_leases, ingestion_jobs, audio_assets, ingestion_sessions")

    def test_migration_runner_preserves_semicolons_in_literals_and_dollar_blocks(self) -> None:
        import psycopg

        with tempfile.TemporaryDirectory() as temporary:
            migration = Path(temporary) / "9999_parser_probe.sql"
            migration.write_text(
                """
                CREATE TABLE migration_parser_probe (value text);
                DO $migration$
                BEGIN
                    INSERT INTO migration_parser_probe(value) VALUES ('left;right');
                END;
                $migration$;
                """,
                encoding="utf-8",
            )
            self.assertEqual(apply_migrations(self.admin_dsn, temporary), (9999,))

        with psycopg.connect(self.admin_dsn) as connection:
            row = connection.execute("SELECT value FROM migration_parser_probe").fetchone()
            self.assertEqual(row[0], "left;right")
            connection.execute("DROP TABLE migration_parser_probe")
            connection.execute("DELETE FROM voxpipe_schema_migrations WHERE version = 9999")

    def test_migration_runner_serializes_concurrent_invocations(self) -> None:
        import psycopg

        with tempfile.TemporaryDirectory() as temporary:
            migration = Path(temporary) / "9998_concurrent_probe.sql"
            migration.write_text(
                """
                CREATE TABLE migration_concurrency_probe (id integer PRIMARY KEY);
                INSERT INTO migration_concurrency_probe(id) VALUES (1);
                """,
                encoding="utf-8",
            )
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(
                    lambda _: apply_migrations(self.admin_dsn, temporary),
                    range(2),
                ))
            self.assertCountEqual(results, [(9998,), ()])

        with psycopg.connect(self.admin_dsn) as connection:
            rows = connection.execute("SELECT id FROM migration_concurrency_probe").fetchall()
            self.assertEqual(rows, [(1,)])
            connection.execute("DROP TABLE migration_concurrency_probe")
            connection.execute("DELETE FROM voxpipe_schema_migrations WHERE version = 9998")

    def test_transcript_storage_is_append_only_tenant_scoped_and_searchable(self) -> None:
        import psycopg

        tenant_a, tenant_b = str(uuid4()), str(uuid4())
        asset_a = str(uuid4())
        asset_b = str(uuid4())
        now = self.now()
        for tenant, asset in ((tenant_a, asset_a), (tenant_b, asset_b)):
            self.repository.create_asset({
                "asset_id": asset, "tenant_id": tenant, "updated_at": now,
                "created_at": now, "content_type": "audio/wav", "size_bytes": 1,
                "sha256": "a" * 64,
            })

        transcript_id, segment_id, speaker_id = str(uuid4()), str(uuid4()), str(uuid4())
        second_segment_id = str(uuid4())
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            connection.execute(
                """INSERT INTO transcripts
                (tenant_id, transcript_id, asset_id, revision, language, text, provider, model,
                 model_version, audio_sha256, generated_at)
                VALUES (%s,%s,%s,1,'fa-IR','سلام جلسه شروع شد. جلسه جلسه مهم','fixture','test-model','1',%s,%s)""",
                (tenant_a, transcript_id, asset_a, "a" * 64, now),
            )
            connection.execute(
                "INSERT INTO transcript_speakers (tenant_id, transcript_id, revision, speaker_id, label) VALUES (%s,%s,1,%s,'speaker_1')",
                (tenant_a, transcript_id, speaker_id),
            )
            connection.execute(
                """INSERT INTO transcript_segments
                (tenant_id, transcript_id, revision, segment_id, start_ms, end_ms, text, speaker_id)
                VALUES (%s,%s,1,%s,0,1200,'سلام جلسه شروع شد',%s),
                       (%s,%s,1,%s,1300,2200,'جلسه جلسه مهم',%s)""",
                (tenant_a, transcript_id, segment_id, speaker_id,
                 tenant_a, transcript_id, second_segment_id, speaker_id),
            )
            connection.execute(
                """INSERT INTO transcript_words
                (tenant_id, transcript_id, revision, segment_id, word_index, start_ms, end_ms, text)
                VALUES (%s,%s,1,%s,0,0,300,'سلام')""",
                (tenant_a, transcript_id, segment_id),
            )
            connection.execute(
                """INSERT INTO transcripts
                (tenant_id, transcript_id, asset_id, revision, language, text, provider, model,
                 model_version, audio_sha256, generated_at)
                VALUES (%s,%s,%s,2,'fa-IR','جلسه نسخه دوم','fixture','test-model','2',%s,%s)""",
                (tenant_a, transcript_id, asset_a, "b" * 64, now),
            )
            connection.execute(
                """INSERT INTO transcript_speakers
                (tenant_id, transcript_id, revision, speaker_id, label)
                VALUES (%s,%s,2,%s,'speaker_1')""",
                (tenant_a, transcript_id, speaker_id),
            )
            connection.execute(
                """INSERT INTO transcript_segments
                (tenant_id, transcript_id, revision, segment_id, start_ms, end_ms, text, speaker_id)
                VALUES (%s,%s,2,%s,0,900,'جلسه نسخه دوم',%s)""",
                (tenant_a, transcript_id, str(uuid4()), speaker_id),
            )

        with psycopg.connect(self.app_dsn) as connection:
            # Missing tenant context must fail closed for every transcript-derived table.
            self.assertEqual(connection.execute("SELECT count(*) FROM transcripts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM transcript_segments").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM transcript_words").fetchone()[0], 0)

        # RLS must also reject writes without a tenant context.
        with psycopg.connect(self.app_dsn) as connection:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with connection.transaction():
                    connection.execute(
                        """INSERT INTO transcripts
                        (tenant_id, transcript_id, asset_id, revision, language, text,
                         provider, model, audio_sha256, generated_at)
                        VALUES (%s,%s,%s,1,'fa-IR','unauthorized','fixture','test-model',%s,%s)""",
                        (tenant_a, str(uuid4()), asset_a, "a" * 64, now),
                    )

        # A tenant cannot attach its transcript to another tenant's source asset.
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_b),))
            with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                with connection.transaction():
                    connection.execute(
                        """INSERT INTO transcripts
                        (tenant_id, transcript_id, asset_id, revision, language, text,
                         provider, model, audio_sha256, generated_at)
                        VALUES (%s,%s,%s,1,'fa-IR','cross-tenant','fixture','test-model',%s,%s)""",
                        (tenant_b, str(uuid4()), asset_a, "a" * 64, now),
                    )

        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_b),))
            self.assertEqual(connection.execute("SELECT count(*) FROM transcripts").fetchone()[0], 0)
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute("UPDATE transcripts SET text='tampered' WHERE transcript_id=%s", (transcript_id,))

        rows = self.repository.search_transcript_segments(
            tenant_a, "جلسه", transcript_id=transcript_id, language="fa-IR",
            speaker_id=speaker_id, start_ms=0, end_ms=3000, limit=10, revision=1,
        )
        self.assertEqual(len(rows), 2)
        # More occurrences of the term rank higher; ties remain stable by time and ID.
        self.assertEqual(str(rows[0]["segment_id"]), second_segment_id)
        self.assertEqual(str(rows[1]["segment_id"]), segment_id)
        self.assertGreater(rows[0]["rank"], rows[1]["rank"])
        self.assertEqual(str(rows[0]["asset_id"]), asset_a)
        self.assertEqual(rows[0]["revision"], 1)
        all_revisions = self.repository.search_transcript_segments(
            tenant_a, "جلسه", transcript_id=transcript_id, asset_id=asset_a,
        )
        self.assertEqual(len(all_revisions), 3)
        self.assertEqual({row["revision"] for row in all_revisions}, {1, 2})
        revision_two = self.repository.search_transcript_segments(
            tenant_a, "جلسه", asset_id=asset_a, revision=2,
        )
        self.assertEqual(len(revision_two), 1)
        self.assertEqual(revision_two[0]["revision"], 2)
        wrong_source = self.repository.search_transcript_segments(
            tenant_a, "جلسه", asset_id=str(uuid4()),
        )
        self.assertEqual(wrong_source, [])
        page = self.repository.search_transcript_segments(
            tenant_a, "جلسه", transcript_id=transcript_id, revision=1, limit=1, offset=1
        )
        self.assertEqual(len(page), 1)
        self.assertEqual(str(page[0]["segment_id"]), segment_id)
        self.assertEqual(
            self.repository.search_transcript_segments(tenant_b, "جلسه"), []
        )
        with self.assertRaises(ValueError):
            self.repository.search_transcript_segments(tenant_a, " ")
        with self.assertRaises(ValueError):
            self.repository.search_transcript_segments(tenant_a, "جلسه", limit=101)
        with self.assertRaises(ValueError):
            self.repository.search_transcript_segments(tenant_a, "جلسه", asset_id="not-a-uuid")
        with self.assertRaises(ValueError):
            self.repository.search_transcript_segments(tenant_a, "جلسه", revision=0)
        with self.assertRaises(ValueError):
            self.repository.search_transcript_segments(tenant_a, "جلسه", revision=True)

        # Asset deletion cascades transcript revisions, segments, speakers and words.
        self.assertTrue(self.repository.delete_asset(tenant_a, asset_a))
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            self.assertEqual(connection.execute("SELECT count(*) FROM transcripts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM transcript_words").fetchone()[0], 0)

    def test_transcript_repository_creates_reads_and_preserves_immutable_revisions(self) -> None:
        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        self.repository.create_asset({**asset, "sha256": "a" * 64, "content_type": "audio/wav", "size_bytes": 1})
        transcript_id = str(uuid4())
        speaker_id = str(uuid4())
        segment_id = str(uuid4())
        transcript = {
            "tenant_id": tenant_id,
            "transcript_id": transcript_id,
            "asset_id": asset["asset_id"],
            "revision": 1,
            "language": "fa-IR",
            "text": "سلام جلسه شروع شد",
            "provider": "fixture",
            "model": "test-model",
            "model_version": "1",
            "audio_sha256": "a" * 64,
            "generated_at": self.now(),
            "speakers": [{"speaker_id": speaker_id, "label": "speaker_1", "confidence": 0.98}],
            "segments": [{
                "segment_id": segment_id, "start_ms": 0, "end_ms": 1200,
                "text": "سلام جلسه شروع شد", "confidence": 0.99,
                "speaker_id": speaker_id,
                "words": [
                    {"word_index": 0, "start_ms": 0, "end_ms": 300, "text": "سلام"},
                    {"word_index": 1, "start_ms": 350, "end_ms": 700, "text": "جلسه"},
                ],
            }],
        }
        created = self.repository.create_transcript_revision(transcript)
        self.assertEqual(created["revision"], 1)
        self.assertEqual(created["segments"][0]["text"], "سلام جلسه شروع شد")
        self.assertEqual(len(created["segments"][0]["words"]), 2)
        self.assertEqual(str(created["speakers"][0]["speaker_id"]), speaker_id)
        self.assertIsNone(self.repository.get_transcript_revision(str(uuid4()), transcript_id))
        repeated = self.repository.create_transcript_revision(transcript)
        self.assertEqual(repeated["revision"], created["revision"])
        self.assertEqual(repeated["text"], created["text"])
        conflicting = {**transcript, "text": "متن متفاوت"}
        with self.assertRaises(IngestionRepositoryConflict):
            self.repository.create_transcript_revision(conflicting)

        second_revision = {
            **transcript,
            "revision": 2,
            "text": "سلام جلسه شروع شد و تمام شد",
            "segments": [{
                **transcript["segments"][0],
                "segment_id": str(uuid4()),
                "end_ms": 1800,
                "text": "سلام جلسه شروع شد و تمام شد",
            }],
        }
        self.repository.create_transcript_revision(second_revision)
        latest = self.repository.get_transcript_revision(tenant_id, transcript_id)
        original = self.repository.get_transcript_revision(tenant_id, transcript_id, 1)
        self.assertEqual(latest["revision"], 2)
        self.assertEqual(original["revision"], 1)
        self.assertEqual(original["text"], "سلام جلسه شروع شد")

    def test_provider_retention_ledger_survives_local_asset_erasure(self) -> None:
        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        self.repository.create_asset({**asset, "sha256": "a" * 64, "content_type": "audio/wav", "size_bytes": 1})
        transcript_id = str(uuid4())
        event = {
            "tenant_id": tenant_id,
            "asset_id": asset["asset_id"],
            "transcript_id": transcript_id,
            "revision": 1,
            "provider": "deepgram",
            "provider_request_id": "deepgram-request-123",
            "provider_opt_out": True,
            "generated_at": self.now(),
        }
        self.repository.record_provider_retention_events(event)

        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (tenant_id,))
            rows = connection.execute(
                """SELECT provider_request_id, data_category, status, reason_code,
                          review_after, expires_at
                   FROM ingestion_provider_retention_events
                   WHERE tenant_id=%s AND asset_id=%s
                   ORDER BY data_category""",
                (tenant_id, asset["asset_id"]),
            ).fetchall()
            self.assertEqual(len(rows), 3)
            by_category = {row[1]: row for row in rows}
            self.assertEqual(by_category["audio_transcript_content"][2], "policy_opt_out_requested")
            self.assertEqual(by_category["request_metadata"][2], "retained_by_policy")
            self.assertIsNotNone(by_category["request_metadata"][4])
            self.assertIsNone(by_category["request_metadata"][5])
            self.assertEqual(by_category["summarized_usage"][2], "retained_by_policy")
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM ingestion_provider_retention_events WHERE tenant_id=%s",
                    (str(uuid4()),),
                ).fetchone()[0],
                0,
            )
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute(
                    "UPDATE ingestion_provider_retention_events SET status='verified_deleted' WHERE tenant_id=%s",
                    (tenant_id,),
                )
            connection.rollback()

        self.assertTrue(self.repository.delete_asset(tenant_id, asset["asset_id"]))
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (tenant_id,))
            self.assertEqual(
                connection.execute(
                    "SELECT count(*) FROM ingestion_provider_retention_events WHERE tenant_id=%s AND asset_id=%s",
                    (tenant_id, asset["asset_id"]),
                ).fetchone()[0],
                3,
            )

    def test_concurrent_transcript_revision_writes_allow_exactly_one_winner(self) -> None:
        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        self.repository.create_asset({**asset, "sha256": "c" * 64, "content_type": "audio/wav", "size_bytes": 1})
        transcript = {
            "tenant_id": tenant_id,
            "transcript_id": str(uuid4()),
            "asset_id": asset["asset_id"],
            "revision": 1,
            "language": "fa-IR",
            "text": "یک متن آزمایشی",
            "provider": "fixture",
            "model": "test-model",
            "audio_sha256": "c" * 64,
            "generated_at": self.now(),
            "segments": [{
                "segment_id": str(uuid4()), "start_ms": 0, "end_ms": 500,
                "text": "یک متن آزمایشی",
            }],
        }

        def attempt(_: int):
            return self.repository.create_transcript_revision(transcript)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(attempt, (1, 2)))
        self.assertEqual(results[0]["revision"], 1)
        self.assertEqual(results[1]["revision"], 1)
        self.assertEqual(results[0]["text"], results[1]["text"])
        stored = self.repository.get_transcript_revision(tenant_id, transcript["transcript_id"])
        self.assertEqual(stored["revision"], 1)
        self.assertEqual(stored["text"], transcript["text"])

    def test_transcript_repository_rejects_unknown_speakers_before_writing(self) -> None:
        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        self.repository.create_asset({**asset, "sha256": "b" * 64, "content_type": "audio/wav", "size_bytes": 1})
        transcript = {
            "tenant_id": tenant_id,
            "transcript_id": str(uuid4()),
            "asset_id": asset["asset_id"],
            "revision": 1,
            "language": "fa-IR",
            "text": "متن",
            "provider": "fixture",
            "model": "test-model",
            "audio_sha256": "b" * 64,
            "generated_at": self.now(),
            "segments": [{
                "segment_id": str(uuid4()), "start_ms": 0, "end_ms": 100,
                "text": "متن", "speaker_id": str(uuid4()),
            }],
        }
        with self.assertRaisesRegex(ValueError, "unknown speaker"):
            self.repository.create_transcript_revision(transcript)
        self.assertIsNone(
            self.repository.get_transcript_revision(tenant_id, transcript["transcript_id"])
        )

    def tearDown(self) -> None:
        pass

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def session(self, *, tenant_id: str | None = None, key: str = "postgres-idempotency-0001") -> dict:
        timestamp = self.now()
        return {
            "session_id": str(uuid4()),
            "tenant_id": tenant_id or str(uuid4()),
            "idempotency_key": key,
            "state": "created",
            "upload": {
                "expected_size_bytes": 1,
                "received_size_bytes": 1,
                "expected_sha256": "a" * 64,
            },
            "created_at": timestamp,
            "updated_at": timestamp,
        }

    def asset(self, tenant_id: str) -> dict:
        timestamp = self.now()
        return {
            "asset_id": str(uuid4()),
            "tenant_id": tenant_id,
            "created_at": timestamp,
            "updated_at": timestamp,
        }

    def test_versioned_migrations_upgrade_from_v1_and_are_idempotent(self) -> None:
        import psycopg

        self.assertEqual(self.initial_versions, (1,))
        self.assertEqual(self.upgrade_versions, (2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25))
        self.assertEqual(self.noop_versions, ())
        with psycopg.connect(self.admin_dsn) as connection:
            for table in ("ingestion_sessions", "audio_assets", "ingestion_jobs", "ingestion_upload_leases", "ingestion_audit_events", "ingestion_worker_heartbeats", "webhook_subscriptions", "webhook_deliveries", "webhook_delivery_attempts"):
                row = connection.execute(
                    "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s",
                    (table,),
                ).fetchone()
                self.assertEqual(row, (True, True))
            column = connection.execute(
                """
                SELECT data_type FROM information_schema.columns
                WHERE table_name='provider_circuit_breakers'
                  AND column_name='probe_expires_at'
                """
            ).fetchone()
            self.assertEqual(column, ("timestamp with time zone",))
            constraint = connection.execute(
                """
                SELECT 1 FROM pg_constraint
                WHERE conname='ck_provider_breaker_probe_expiry_pair'
                """
            ).fetchone()
            self.assertIsNotNone(constraint)

    def test_insert_idempotency_and_tenant_isolation(self) -> None:
        session = self.session()
        created, was_created = self.repository.create_or_get_session(session)
        duplicate, duplicate_created = self.repository.create_or_get_session(
            {**session, "session_id": str(uuid4())}
        )
        self.assertTrue(was_created)
        self.assertFalse(duplicate_created)
        self.assertEqual(created, duplicate)

        other_tenant = str(uuid4())
        self.assertIsNone(self.repository.get_session(other_tenant, session["session_id"]))
        self.assertIsNone(
            self.repository.get_session_by_idempotency(other_tenant, session["idempotency_key"])
        )

    def test_asset_crud_is_tenant_scoped_and_idempotent(self) -> None:
        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        created = self.repository.create_asset(asset)
        repeated = self.repository.create_asset(asset)
        self.assertEqual(created, repeated)
        self.assertEqual(self.repository.get_asset(tenant_id, asset["asset_id"]), asset)
        self.assertIsNone(self.repository.get_asset(str(uuid4()), asset["asset_id"]))
        self.assertTrue(self.repository.delete_asset(tenant_id, asset["asset_id"]))
        self.assertFalse(self.repository.delete_asset(tenant_id, asset["asset_id"]))

    def test_missing_speech_workflow_scan_is_idempotent_and_tenant_scoped(self) -> None:
        tenant_id = str(uuid4())
        asset = {
            **self.asset(tenant_id),
            "state": "accepted",
            "source": {"kind": "file_upload"},
            "media": {"mime_type": "audio/wav"},
        }
        self.repository.create_asset(asset)

        other_tenant = str(uuid4())
        other_asset = {
            **self.asset(other_tenant),
            "state": "accepted",
            "source": {"kind": "file_upload"},
            "media": {"mime_type": "audio/wav"},
        }
        self.repository.create_asset(other_asset)

        non_upload = {
            **self.asset(tenant_id),
            "state": "accepted",
            "source": {"kind": "external_import"},
            "media": {"mime_type": "audio/wav"},
        }
        self.repository.create_asset(non_upload)
        non_audio = {
            **self.asset(tenant_id),
            "state": "accepted",
            "source": {"kind": "file_upload"},
            "media": {"mime_type": "application/pdf"},
        }
        self.repository.create_asset(non_audio)

        pending = self.repository.list_assets_missing_speech_workflow(tenant_id, limit=10)
        self.assertEqual([item["asset_id"] for item in pending], [asset["asset_id"]])
        self.assertEqual(
            [item["asset_id"] for item in self.repository.list_assets_missing_speech_workflow(other_tenant)],
            [other_asset["asset_id"]],
        )

        workflow_repository = PostgresWorkflowRepository(self.app_dsn)
        workflow_id = str(uuid4())
        transcript_id = str(uuid4())
        workflow_repository.create_workflow(
            workflow_id=workflow_id,
            tenant_id=tenant_id,
            workflow_type="speech-transcription",
            workflow_version="1.0.0",
            idempotency_key=f"speech-transcription:v1:{asset['asset_id']}",
            asset_id=asset["asset_id"],
            steps=[WorkflowStepSpec(
                step_id=str(uuid4()),
                name="speech.transcribe",
                input_refs={
                    "asset_id": asset["asset_id"],
                    "transcript_id": transcript_id,
                    "revision": 1,
                    "word_timestamps": True,
                    "diarization": False,
                },
            )],
        )
        self.assertEqual(self.repository.list_assets_missing_speech_workflow(tenant_id), [])
        with self.assertRaises(ValueError):
            self.repository.list_assets_missing_speech_workflow(tenant_id, limit=0)

    def test_concurrent_identical_asset_writes_create_one_record(self) -> None:
        asset = self.asset(str(uuid4()))
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(self.repository.create_asset, [asset, asset]))
        self.assertEqual(results[0], results[1])
        self.assertEqual(self.repository.get_asset(asset["tenant_id"], asset["asset_id"]), asset)

    def test_claim_lease_is_exclusive_and_can_be_reclaimed_after_expiry(self) -> None:
        session = self.session()
        session["state"] = "processing"
        self.repository.create_or_get_session(session)
        now = "2026-11-19T00:00:00.000Z"
        first = self.repository.claim_session(
            session["tenant_id"], session["session_id"], str(uuid4()),
            now, "2026-11-19T00:05:00.000Z",
        )
        self.assertEqual(first["lease"]["attempt"], 1)
        second = self.repository.claim_session(
            session["tenant_id"], session["session_id"], str(uuid4()),
            "2026-11-19T00:01:00.000Z", "2026-11-19T00:06:00.000Z",
        )
        self.assertIsNone(second)
        third = self.repository.claim_session(
            session["tenant_id"], session["session_id"], str(uuid4()),
            "2026-11-19T00:06:00.000Z", "2026-11-19T00:11:00.000Z",
        )
        self.assertEqual(third["lease"]["attempt"], 2)

    def test_state_compare_and_swap_rolls_back_on_mismatch(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        updated = {**session, "state": "receiving", "updated_at": self.now()}
        with self.assertRaises(IngestionRepositoryConflict):
            self.repository.update_session(
                session["tenant_id"], session["session_id"], "processing", updated
            )
        self.assertEqual(
            self.repository.get_session(session["tenant_id"], session["session_id"])["state"],
            "created",
        )
        saved = self.repository.update_session(
            session["tenant_id"], session["session_id"], "created", updated
        )
        self.assertEqual(saved["state"], "receiving")

    def test_recovery_scan_ignores_incomplete_upload_sessions(self) -> None:
        tenant_id = str(uuid4())
        incomplete = self.session(tenant_id=tenant_id, key="postgres-incomplete-upload-0001")
        incomplete["upload"] = {
            "expected_size_bytes": 4096,
            "received_size_bytes": 0,
            "expected_sha256": "a" * 64,
        }
        self.repository.create_or_get_session(incomplete)
        complete = self.session(tenant_id=tenant_id, key="postgres-complete-upload-0001")
        complete["upload"] = {
            "expected_size_bytes": 4096,
            "received_size_bytes": 4096,
            "expected_sha256": "b" * 64,
        }
        self.repository.create_or_get_session(complete)
        recoverable = self.repository.list_recoverable_sessions(
            self.now(), 10, tenant_id=tenant_id
        )
        recovered_ids = {item["session_id"] for item in recoverable}
        self.assertNotIn(incomplete["session_id"], recovered_ids)
        self.assertIn(complete["session_id"], recovered_ids)


    def test_legacy_recovery_scan_skips_sessions_owned_by_durable_queue(self) -> None:
        tenant_id = str(uuid4())
        session = self.session(tenant_id=tenant_id, key="postgres-queue-owned-session-0001")
        session["upload"] = {
            "expected_size_bytes": 512,
            "received_size_bytes": 512,
            "expected_sha256": "c" * 64,
        }
        self.repository.create_or_get_session(session)
        self.queue.enqueue(tenant_id, session["session_id"])
        recoverable = self.repository.list_recoverable_sessions(
            self.now(), 10, tenant_id=tenant_id
        )
        self.assertNotIn(session["session_id"], {item["session_id"] for item in recoverable})


    def test_recovery_scans_require_and_enforce_tenant_scope(self) -> None:
        tenant_a, tenant_b = str(uuid4()), str(uuid4())
        session_a = self.session(tenant_id=tenant_a, key="postgres-tenant-a-0001")
        session_b = self.session(tenant_id=tenant_b, key="postgres-tenant-b-0001")
        self.repository.create_or_get_session(session_a)
        self.repository.create_or_get_session(session_b)

        recovered = self.repository.list_recoverable_sessions(self.now(), 10, tenant_id=tenant_a)
        self.assertEqual([item["session_id"] for item in recovered], [session_a["session_id"]])
        by_state = self.repository.list_sessions_by_state("created", 10, tenant_id=tenant_b)
        self.assertEqual([item["session_id"] for item in by_state], [session_b["session_id"]])
        with self.assertRaises(ValueError):
            self.repository.list_recoverable_sessions(self.now(), 10)

    def test_concurrent_duplicate_submissions_create_one_session(self) -> None:
        tenant_id = str(uuid4())
        first = self.session(tenant_id=tenant_id, key="postgres-concurrent-0001")
        second = {**first, "session_id": str(uuid4())}

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(self.repository.create_or_get_session, [first, second]))

        self.assertEqual(sum(created for _, created in results), 1)
        self.assertEqual(results[0][0], results[1][0])

    def test_rls_hides_rows_without_transaction_local_tenant_context(self) -> None:
        import psycopg

        session = self.session()
        self.repository.create_or_get_session(session)
        with psycopg.connect(self.app_dsn) as connection:
            rows = connection.execute("SELECT session_id FROM ingestion_sessions").fetchall()
        self.assertEqual(rows, [])


    def test_job_enqueue_is_idempotent_and_tenant_scoped(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        first = self.queue.enqueue(session["tenant_id"], session["session_id"])
        duplicate = self.queue.enqueue(session["tenant_id"], session["session_id"])
        self.assertEqual(first["job_id"], duplicate["job_id"])
        self.assertEqual(first["state"], "pending")
        self.assertIsNone(self.queue.get(str(uuid4()), first["job_id"]))


    def test_queue_metrics_are_tenant_scoped_and_track_processing_duration(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        self.queue.enqueue(session["tenant_id"], session["session_id"])
        pending = self.queue.metrics(session["tenant_id"])
        self.assertEqual(pending["pending_depth"], 1)
        self.assertEqual(pending["active_leases"], 0)

        worker_id = str(uuid4())
        claimed = self.queue.claim_next(session["tenant_id"], worker_id)
        self.assertIsNotNone(claimed["started_at"])
        active = self.queue.metrics(session["tenant_id"])
        self.assertEqual(active["pending_depth"], 0)
        self.assertEqual(active["active_leases"], 1)

        self.queue.complete(session["tenant_id"], claimed["job_id"], worker_id)
        completed = self.queue.metrics(session["tenant_id"])
        self.assertEqual(completed["active_leases"], 0)
        self.assertEqual(completed["dead_letter_count"], 0)
        self.assertGreaterEqual(completed["completed_processing_seconds_avg"], 0)
        self.assertEqual(self.queue.metrics(str(uuid4()))["pending_depth"], 0)

    def test_concurrent_workers_claim_a_job_at_most_once(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        self.queue.enqueue(session["tenant_id"], session["session_id"])
        workers = [str(uuid4()), str(uuid4())]
        with ThreadPoolExecutor(max_workers=2) as executor:
            claims = list(executor.map(
                lambda worker: self.queue.claim_next(session["tenant_id"], worker),
                workers,
            ))
        claimed = [claim for claim in claims if claim is not None]
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["attempts"], 1)
        self.assertIsNotNone(claimed[0]["started_at"])

    def test_expired_job_lease_is_reclaimed_and_stale_owner_cannot_ack(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        job = self.queue.enqueue(session["tenant_id"], session["session_id"], max_attempts=3)
        first_worker, second_worker = str(uuid4()), str(uuid4())
        first = self.queue.claim_next(session["tenant_id"], first_worker, lease_seconds=1)
        self.assertEqual(first["job_id"], job["job_id"])
        time.sleep(1.1)
        second = self.queue.claim_next(session["tenant_id"], second_worker, lease_seconds=30)
        self.assertEqual(second["job_id"], job["job_id"])
        self.assertEqual(second["attempts"], 2)
        with self.assertRaises(JobLeaseLost):
            self.queue.complete(session["tenant_id"], job["job_id"], first_worker)
        completed = self.queue.complete(session["tenant_id"], job["job_id"], second_worker)
        self.assertEqual(completed["state"], "completed")

    def test_retryable_failures_are_bounded_and_dead_lettered(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        job = self.queue.enqueue(session["tenant_id"], session["session_id"], max_attempts=2)
        worker = str(uuid4())
        self.queue.claim_next(session["tenant_id"], worker)
        rescheduled = self.queue.fail(
            session["tenant_id"], job["job_id"], worker,
            "PROVIDER_TEMPORARY_FAILURE", retryable=True, retry_delay_seconds=0,
        )
        self.assertEqual(rescheduled["state"], "pending")
        second = self.queue.claim_next(session["tenant_id"], worker)
        self.assertEqual(second["attempts"], 2)
        dead = self.queue.fail(
            session["tenant_id"], job["job_id"], worker,
            "PROVIDER_TEMPORARY_FAILURE", retryable=True, retry_delay_seconds=0,
        )
        self.assertEqual(dead["state"], "dead")
        self.assertEqual(dead["last_error_code"], "PROVIDER_TEMPORARY_FAILURE")
        queue_metrics = self.queue.metrics(session["tenant_id"])
        self.assertEqual(queue_metrics["retry_count"], 1)
        self.assertEqual(queue_metrics["dead_letter_count"], 1)
        self.assertEqual(self.repository.get_session(session["tenant_id"], session["session_id"])["state"], "failed")
        self.assertIsNone(self.queue.claim_next(session["tenant_id"], worker))

    def test_non_retryable_failure_dead_letters_immediately(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        job = self.queue.enqueue(session["tenant_id"], session["session_id"])
        worker = str(uuid4())
        self.queue.claim_next(session["tenant_id"], worker)
        failed = self.queue.fail(
            session["tenant_id"], job["job_id"], worker,
            "INGESTION_INVALID_MEDIA", retryable=False,
        )
        self.assertEqual(failed["state"], "dead")
        self.assertEqual(self.repository.get_session(session["tenant_id"], session["session_id"])["state"], "failed")

    def test_expired_final_attempt_dead_letters_job_and_session(self) -> None:
        session = self.session()
        session["state"] = "processing"
        self.repository.create_or_get_session(session)
        job = self.queue.enqueue(session["tenant_id"], session["session_id"], max_attempts=1)
        worker = str(uuid4())
        claimed = self.queue.claim_next(session["tenant_id"], worker, lease_seconds=1)
        self.assertEqual(claimed["job_id"], job["job_id"])
        time.sleep(1.1)
        self.assertIsNone(self.queue.claim_next(session["tenant_id"], str(uuid4())))
        stored_job = self.queue.get(session["tenant_id"], job["job_id"])
        stored_session = self.repository.get_session(session["tenant_id"], session["session_id"])
        self.assertEqual(stored_job["state"], "dead")
        self.assertEqual(stored_session["state"], "failed")
        self.assertEqual(stored_session["failure"]["code"], "INGESTION_RETRY_EXHAUSTED")

    def test_cancel_atomically_cancels_job_and_session(self) -> None:
        session = self.session()
        self.repository.create_or_get_session(session)
        job = self.queue.enqueue(session["tenant_id"], session["session_id"])
        self.assertTrue(self.queue.cancel(session["tenant_id"], job["job_id"]))
        self.assertFalse(self.queue.cancel(session["tenant_id"], job["job_id"]))
        self.assertEqual(self.queue.get(session["tenant_id"], job["job_id"])["state"], "cancelled")
        self.assertEqual(
            self.repository.get_session(session["tenant_id"], session["session_id"])["state"],
            "cancelled",
        )

    def test_cancel_leased_job_fences_worker_and_cancels_processing_session(self) -> None:
        session = self.session()
        session["state"] = "processing"
        self.repository.create_or_get_session(session)
        job = self.queue.enqueue(session["tenant_id"], session["session_id"])
        worker = str(uuid4())
        claimed = self.queue.claim_next(session["tenant_id"], worker)
        self.assertEqual(claimed["state"], "leased")
        self.assertTrue(self.queue.cancel(session["tenant_id"], job["job_id"]))
        self.assertEqual(self.queue.get(session["tenant_id"], job["job_id"])["state"], "cancelled")
        self.assertEqual(
            self.repository.get_session(session["tenant_id"], session["session_id"])["state"],
            "cancelled",
        )
        with self.assertRaises(JobLeaseLost):
            self.queue.complete(session["tenant_id"], job["job_id"], worker)

    def test_job_rows_are_hidden_without_tenant_context(self) -> None:
        import psycopg

        session = self.session()
        self.repository.create_or_get_session(session)
        self.queue.enqueue(session["tenant_id"], session["session_id"])
        with psycopg.connect(self.app_dsn) as connection:
            rows = connection.execute("SELECT job_id FROM ingestion_jobs").fetchall()
        self.assertEqual(rows, [])


    def test_worker_heartbeats_are_tenant_scoped_and_support_graceful_stop(self) -> None:
        import psycopg

        tenant_a, tenant_b = str(uuid4()), str(uuid4())
        worker_a, worker_b = str(uuid4()), str(uuid4())
        self.queue.register_worker(tenant_a, worker_a)
        self.queue.register_worker(tenant_b, worker_b)
        self.queue.set_worker_state(tenant_a, worker_a, "busy")
        self.queue.heartbeat_worker(tenant_a, worker_a)

        with psycopg.connect(self.app_dsn) as connection:
            self.assertEqual(
                connection.execute("SELECT worker_id FROM ingestion_worker_heartbeats").fetchall(),
                [],
                "forced RLS must hide worker rows without tenant context",
            )
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            row = connection.execute(
                "SELECT state, last_job_started_at, stopped_at FROM ingestion_worker_heartbeats WHERE worker_id=%s",
                (worker_a,),
            ).fetchone()
            self.assertEqual(row[0], "busy")
            self.assertIsNotNone(row[1])
            self.assertIsNone(row[2])

        self.queue.set_worker_state(tenant_a, worker_a, "idle")
        self.queue.stop_worker(tenant_a, worker_a)
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            row = connection.execute(
                "SELECT state, stopped_at FROM ingestion_worker_heartbeats WHERE worker_id=%s",
                (worker_a,),
            ).fetchone()
            self.assertEqual(row[0], "stopped")
            self.assertIsNotNone(row[1])

        with self.assertRaises(WorkerHeartbeatMissing):
            self.queue.heartbeat_worker(tenant_a, worker_a)
        with self.assertRaises(WorkerHeartbeatMissing):
            self.queue.heartbeat_worker(tenant_b, worker_a)

    def test_structured_extraction_persistence_is_idempotent_tenant_scoped_and_append_only(self) -> None:
        import psycopg
        from voxpipe.structuring.contracts import EvidenceSpan, ExtractionProvenance, StructuredClaim, StructuredIntelligence
        from voxpipe.structuring.postgres import PostgresStructuredIntelligenceRepository

        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        self.repository.create_asset({**asset, "sha256": "b" * 64, "content_type": "audio/wav", "size_bytes": 1})
        transcript_id, segment_id = str(uuid4()), str(uuid4())
        self.repository.create_transcript_revision({
            "tenant_id": tenant_id, "transcript_id": transcript_id, "asset_id": asset["asset_id"],
            "revision": 1, "language": "fa-IR", "text": "سلام", "provider": "fixture",
            "model": "test-model", "model_version": "1", "audio_sha256": "b" * 64,
            "generated_at": self.now(), "speakers": [],
            "segments": [{"segment_id": segment_id, "start_ms": 0, "end_ms": 500,
                          "text": "سلام", "confidence": 0.99, "speaker_id": None, "words": []}],
        })
        result = StructuredIntelligence(
            document_id=str(uuid4()), asset_id=asset["asset_id"], transcript_id=transcript_id,
            transcript_revision=1,
            provenance=ExtractionProvenance("fixture", "test-model", "1", "prompt-v1", "1.0.0",
                                             datetime.now(timezone.utc)),
            entities=(StructuredClaim(str(uuid4()), {"name": "سلام", "entity_type": "phrase"}, (EvidenceSpan(segment_id, 0, 4, "سلام"),), 0.9),),
        )
        store = PostgresStructuredIntelligenceRepository(self.app_dsn)
        first = store.create_or_get(tenant_id, "extract-0001", result)
        repeated = store.create_or_get(tenant_id, "extract-0001", result)
        self.assertEqual(first, repeated)
        self.assertEqual(store.get(tenant_id, first["extraction_id"]), first)
        self.assertIsNone(store.get(str(uuid4()), first["extraction_id"]))
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (tenant_id,))
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                connection.execute("UPDATE structured_extractions SET result='{}'::jsonb WHERE extraction_id=%s",
                                   (first["extraction_id"],))
        from dataclasses import replace
        from voxpipe.structuring.contracts import StructuredIntelligenceValidationError
        original_claim = result.entities[0]
        fabricated = replace(result, entities=(replace(original_claim, evidence=(EvidenceSpan(segment_id, 0, 4, "جعل"),)),))
        with self.assertRaises(StructuredIntelligenceValidationError):
            store.create_or_get(tenant_id, "fabricated-evidence", fabricated)

        changed = replace(result, entities=(replace(original_claim, value={"name": "متفاوت", "entity_type": "phrase"}),))
        from voxpipe.structuring.postgres import StructuredExtractionConflict, StructuredExtractionSourceNotFound
        with self.assertRaises(StructuredExtractionConflict):
            store.create_or_get(tenant_id, "extract-0001", changed)
        with self.assertRaises(StructuredExtractionSourceNotFound):
            store.create_or_get(str(uuid4()), "cross-tenant", result)


    def test_tenant_erasure_cascades_all_source_derived_rows_and_preserves_other_tenant(self) -> None:
        import psycopg

        tenant_a, tenant_b = str(uuid4()), str(uuid4())
        asset_a = self.asset(tenant_a)
        asset_b = self.asset(tenant_b)
        object_key = f"tenant/{tenant_a}/assets/{asset_a['asset_id']}/source"
        asset_a.update({
            "sha256": "b" * 64,
            "content_type": "audio/wav",
            "size_bytes": 4,
            "storage": {"object_key": object_key},
        })
        asset_b.update({"sha256": "c" * 64, "content_type": "audio/wav", "size_bytes": 4})
        self.repository.create_asset(asset_a)
        self.repository.create_asset(asset_b)

        session = self.session(tenant_id=tenant_a, key="postgres-erasure-session-0001")
        session.update({
            "state": "completed",
            "asset_id": asset_a["asset_id"],
            "source": {"kind": "file_upload"},
            "upload": {"expected_size_bytes": 4, "received_size_bytes": 4},
        })
        self.repository.create_or_get_session(session)

        transcript_id, speaker_id, segment_id = str(uuid4()), str(uuid4()), str(uuid4())
        self.repository.create_transcript_revision({
            "tenant_id": tenant_a,
            "transcript_id": transcript_id,
            "asset_id": asset_a["asset_id"],
            "revision": 1,
            "language": "fa-IR",
            "text": "سلام",
            "provider": "fixture",
            "model": "fixture-model",
            "model_version": "1",
            "audio_sha256": "b" * 64,
            "generated_at": self.now(),
            "speakers": [{"speaker_id": speaker_id, "label": "Speaker 1", "confidence": 0.99}],
            "segments": [{
                "segment_id": segment_id,
                "start_ms": 0,
                "end_ms": 500,
                "text": "سلام",
                "confidence": 0.99,
                "speaker_id": speaker_id,
                "words": [{"word_index": 0, "start_ms": 0, "end_ms": 500, "text": "سلام", "confidence": 0.99}],
            }],
        })

        workflow_id, step_id = str(uuid4()), str(uuid4())
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            vector = "[" + ",".join(["0"] * 384) + "]"
            connection.execute(
                """INSERT INTO transcript_segment_embeddings
                (tenant_id, transcript_id, revision, segment_id, embedding_model,
                 embedding_version, embedding, source_text_sha256)
                VALUES (%s,%s,1,%s,'fixture-embedder','v1',%s::vector,%s)""",
                (tenant_a, transcript_id, segment_id, vector, "d" * 64),
            )
            connection.execute(
                """INSERT INTO structured_extractions
                (tenant_id, extraction_id, document_id, asset_id, transcript_id,
                 transcript_revision, idempotency_key, result)
                VALUES (%s,%s,%s,%s,%s,1,'erasure-extraction-0001','{}'::jsonb)""",
                (tenant_a, str(uuid4()), str(uuid4()), asset_a["asset_id"], transcript_id),
            )
            connection.execute(
                """INSERT INTO workflow_runs
                (tenant_id, workflow_id, asset_id, workflow_type, workflow_version,
                 idempotency_key, state)
                VALUES (%s,%s,%s,'transcription','1','erasure-workflow-0001','pending')""",
                (tenant_a, workflow_id, asset_a["asset_id"]),
            )
            connection.execute(
                """INSERT INTO workflow_steps
                (tenant_id, workflow_id, step_id, ordinal, step_name, state, max_attempts)
                VALUES (%s,%s,%s,0,'transcribe','pending',3)""",
                (tenant_a, workflow_id, step_id),
            )
            erasure_id = str(uuid4())
            requested_at = self.now()
            connection.execute(
                """INSERT INTO ingestion_erasures
                (erasure_id, tenant_id, session_id, asset_id, idempotency_key, state,
                 requested_at, available_at, updated_at)
                VALUES (%s,%s,%s,%s,'postgres-erasure-idempotency-0001','accepted',
                        %s::timestamptz,%s::timestamptz,%s::timestamptz)""",
                (erasure_id, tenant_a, session["session_id"], asset_a["asset_id"],
                 requested_at, requested_at, requested_at),
            )

        hold_id = str(uuid4())
        actor_ref = "a" * 64
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            connection.execute(
                """INSERT INTO legal_holds
                (hold_id, tenant_id, scope_type, scope_id, data_categories,
                 reason_reference, owner_actor_ref, review_after)
                VALUES (%s,%s,'session',%s,ARRAY['audio_transcript_content']::text[],
                        'test-matter-reference',%s,%s::timestamptz)""",
                (hold_id, tenant_a, session["session_id"], actor_ref,
                 (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()),
            )
            connection.execute(
                """INSERT INTO legal_hold_events
                (event_id, tenant_id, hold_id, event_type, actor_ref, metadata)
                VALUES (%s,%s,%s,'registered',%s,
                        '{"scope_type":"session","category_count":1}'::jsonb)""",
                (str(uuid4()), tenant_a, hold_id, actor_ref),
            )

        self.assertTrue(
            self.repository.has_active_legal_hold(
                tenant_a, session["session_id"], asset_a["asset_id"],
            ),
            "session-scoped hold must resolve through the asset's owning ingestion session",
        )
        with self.assertRaises(IngestionRepositoryConflict):
            self.repository.delete_asset(tenant_a, asset_a["asset_id"])

        with tempfile.TemporaryDirectory() as temporary:
            object_store = LocalFilesystemObjectStore(Path(temporary) / "objects")
            object_store.put(object_key, io.BytesIO(b"audio"))
            reconciler = IngestionOrphanReconciler(
                repository=self.repository,
                object_store=object_store,
                staging_root=None,
            )
            held_report = reconciler.run(tenant_id=tenant_a, limit=20)
            with psycopg.connect(self.app_dsn) as connection:
                connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
                held_state = connection.execute(
                    "SELECT state, last_error_code FROM ingestion_erasures WHERE tenant_id=%s AND erasure_id=%s",
                    (tenant_a, erasure_id),
                ).fetchone()
            self.assertEqual(held_report.erasure_completed, 0)
            self.assertEqual(held_report.erasure_errors, 0)
            self.assertEqual(held_state, ("held", "LEGAL_HOLD_ACTIVE"))
            self.assertIsNotNone(self.repository.get_asset(tenant_a, asset_a["asset_id"]))
            self.assertIsNotNone(object_store.head(object_key))

            with psycopg.connect(self.app_dsn) as connection:
                connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
                connection.execute(
                    """UPDATE legal_holds
                    SET status='released', released_at=now(),
                        released_by_actor_ref=%s, release_reason_code='AUTHORITY_RELEASED'
                    WHERE tenant_id=%s AND hold_id=%s""",
                    (actor_ref, tenant_a, hold_id),
                )
                connection.execute(
                    """INSERT INTO legal_hold_events
                    (event_id, tenant_id, hold_id, event_type, actor_ref, metadata)
                    VALUES (%s,%s,%s,'released',%s,'{"release_reason_code":"AUTHORITY_RELEASED"}'::jsonb)""",
                    (str(uuid4()), tenant_a, hold_id, actor_ref),
                )

            report = reconciler.run(tenant_id=tenant_a, limit=20)
            with psycopg.connect(self.app_dsn) as connection:
                connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
                erasure_state = connection.execute(
                    "SELECT state, last_error_code FROM ingestion_erasures WHERE tenant_id=%s AND erasure_id=%s",
                    (tenant_a, erasure_id),
                ).fetchone()
                last_cleanup = connection.execute(
                    """SELECT metadata FROM ingestion_audit_events
                    WHERE tenant_id=%s AND session_id=%s AND event_type='asset.erasure_cleanup'
                    ORDER BY occurred_at DESC LIMIT 1""",
                    (tenant_a, session["session_id"]),
                ).fetchone()
            self.assertEqual(
                report.erasure_completed, 1,
                f"released erasure did not complete: state={erasure_state!r}, cleanup={last_cleanup!r}",
            )
            self.assertEqual(report.erasure_errors, 0)
            with self.assertRaises(ObjectNotFoundError):
                object_store.head(object_key)

        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_a),))
            for table in (
                "audio_assets", "transcripts", "transcript_speakers", "transcript_segments",
                "transcript_words", "transcript_segment_embeddings", "structured_extractions",
                "workflow_runs", "workflow_steps",
            ):
                count = connection.execute(
                    f"SELECT count(*) FROM {table} WHERE tenant_id=%s", (tenant_a,)
                ).fetchone()[0]
                self.assertEqual(count, 0, f"{table} retained rows after erasure")
            state = connection.execute(
                "SELECT state FROM ingestion_erasures WHERE tenant_id=%s AND erasure_id=%s",
                (tenant_a, erasure_id),
            ).fetchone()
            success_audit = connection.execute(
                """SELECT event_type FROM ingestion_audit_events
                WHERE tenant_id=%s AND session_id=%s
                  AND event_type='asset.erasure_local_data_verified' AND outcome='succeeded'
                ORDER BY occurred_at DESC LIMIT 1""",
                (tenant_a, session["session_id"]),
            ).fetchone()
            self.assertEqual(state[0], "completed")
            self.assertEqual(success_audit[0], "asset.erasure_local_data_verified")
            tombstone = connection.execute(
                "SELECT payload FROM ingestion_sessions WHERE tenant_id=%s AND session_id=%s",
                (tenant_a, session["session_id"]),
            ).fetchone()[0]
            self.assertEqual(tombstone["state"], "cancelled")
            self.assertNotIn("asset_id", tombstone)
            self.assertNotIn("source", tombstone)
            self.assertNotIn("upload", tombstone)
            self.assertNotIn("staging_reference", tombstone)

            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (str(tenant_b),))
            other_tenant_assets = connection.execute(
                "SELECT count(*) FROM audio_assets WHERE tenant_id=%s", (tenant_b,)
            ).fetchone()[0]
            self.assertEqual(other_tenant_assets, 1)



    def test_postgres_erasure_lease_is_reclaimed_after_repository_restart(self) -> None:
        import psycopg

        tenant_id = str(uuid4())
        session = self.session(tenant_id=tenant_id, key="postgres-erasure-restart-0001")
        session["state"] = "completed"
        self.repository.create_or_get_session(session)
        erasure_id = str(uuid4())
        now = datetime.now(timezone.utc)
        now_text = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        first_lease = (now + timedelta(minutes=5)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        first_worker = str(uuid4())
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute(
                "SELECT set_config('voxpipe.tenant_id', %s::text, true)", (tenant_id,)
            )
            connection.execute(
                """INSERT INTO ingestion_erasures
                (erasure_id, tenant_id, session_id, asset_id, idempotency_key, state,
                 requested_at, available_at, updated_at)
                VALUES (%s,%s,%s,NULL,'postgres-erasure-restart-idem-0001','accepted',
                        %s::timestamptz,%s::timestamptz,%s::timestamptz)""",
                (erasure_id, tenant_id, session["session_id"], now_text, now_text, now_text),
            )

        first = self.repository.claim_pending_erasures(
            tenant_id, first_worker, now_text, first_lease, 1
        )
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["attempts"], 1)

        # A fresh repository instance represents a restarted worker process.
        restarted = PostgresIngestionRepository(self.app_dsn)
        expired_now = (now + timedelta(minutes=6)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        second_lease = (now + timedelta(minutes=11)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        second = restarted.claim_pending_erasures(
            tenant_id, str(uuid4()), expired_now, second_lease, 1
        )
        self.assertEqual(len(second), 1)
        self.assertEqual(str(second[0]["erasure_id"]), erasure_id)
        self.assertEqual(second[0]["attempts"], 2)

    def test_postgres_erasure_partial_object_failure_retries_to_completion(self) -> None:
        import psycopg

        tenant_id = str(uuid4())
        asset = self.asset(tenant_id)
        object_key = f"tenant/{tenant_id}/assets/{asset['asset_id']}/source"
        asset.update({
            "sha256": "e" * 64,
            "content_type": "audio/wav",
            "size_bytes": 5,
            "storage": {"object_key": object_key},
        })
        self.repository.create_asset(asset)

        session = self.session(tenant_id=tenant_id, key="postgres-erasure-partial-0001")
        session.update({
            "state": "completed",
            "asset_id": asset["asset_id"],
            "source": {"kind": "file_upload"},
            "upload": {"expected_size_bytes": 5, "received_size_bytes": 5},
        })
        self.repository.create_or_get_session(session)
        erasure_id = str(uuid4())
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute(
                "SELECT set_config('voxpipe.tenant_id', %s::text, true)", (tenant_id,)
            )
            connection.execute(
                """INSERT INTO ingestion_erasures
                (erasure_id, tenant_id, session_id, asset_id, idempotency_key, state,
                 requested_at, available_at, updated_at)
                VALUES (%s,%s,%s,%s,'postgres-erasure-partial-idem-0001','accepted',
                        %s::timestamptz,%s::timestamptz,%s::timestamptz)""",
                (erasure_id, tenant_id, session["session_id"], asset["asset_id"], now, now, now),
            )

        class FailFirstDelete:
            def __init__(self, delegate):
                self.delegate = delegate
                self.failed = False

            def delete(self, key: str) -> bool:
                if not self.failed:
                    self.failed = True
                    raise OSError("simulated transient object-store outage")
                return self.delegate.delete(key)

            def head(self, key: str):
                return self.delegate.head(key)

            def put(self, key: str, stream):
                return self.delegate.put(key, stream)

        with tempfile.TemporaryDirectory() as temporary:
            object_store = LocalFilesystemObjectStore(Path(temporary) / "objects")
            object_store.put(object_key, io.BytesIO(b"audio"))
            reconciler = IngestionOrphanReconciler(
                repository=self.repository,
                object_store=FailFirstDelete(object_store),
                staging_root=None,
            )
            first = reconciler.run(tenant_id=tenant_id, limit=10)
            self.assertEqual(first.erasure_completed, 0)
            self.assertEqual(first.erasure_errors, 1)
            self.assertIsNotNone(self.repository.get_asset(tenant_id, asset["asset_id"]))
            self.assertIsNotNone(object_store.head(object_key))

            with psycopg.connect(self.app_dsn) as connection:
                connection.execute(
                    "SELECT set_config('voxpipe.tenant_id', %s::text, true)", (tenant_id,)
                )
                state = connection.execute(
                    "SELECT state, last_error_code FROM ingestion_erasures WHERE tenant_id=%s AND erasure_id=%s",
                    (tenant_id, erasure_id),
                ).fetchone()
                audit = connection.execute(
                    """SELECT metadata FROM ingestion_audit_events
                    WHERE tenant_id=%s AND session_id=%s AND event_type='asset.erasure_cleanup'
                    ORDER BY occurred_at DESC LIMIT 1""",
                    (tenant_id, session["session_id"]),
                ).fetchone()
                connection.execute(
                    "UPDATE ingestion_erasures SET available_at='2000-01-01T00:00:00Z' WHERE tenant_id=%s AND erasure_id=%s",
                    (tenant_id, erasure_id),
                )
            self.assertEqual(state, ("accepted", "ASSET_ERASURE_CLEANUP_FAILED"))
            self.assertEqual(audit[0]["failure_stage"], "delete_source_object")

            second = reconciler.run(tenant_id=tenant_id, limit=10)
            self.assertEqual(second.erasure_completed, 1)
            self.assertEqual(second.erasure_errors, 0)
            self.assertIsNone(self.repository.get_asset(tenant_id, asset["asset_id"]))
            with self.assertRaises(ObjectNotFoundError):
                object_store.head(object_key)

    def test_erasure_retry_exhaustion_transitions_to_failed_under_app_role(self) -> None:
        import psycopg

        session = self.session(key="postgres-erasure-retry-0001")
        session["state"] = "completed"
        session["asset_id"] = str(uuid4())
        self.repository.create_or_get_session(session)
        erasure_id = str(uuid4())
        worker_id = str(uuid4())
        now = self.now()
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (session["tenant_id"],))
            connection.execute(
                """INSERT INTO ingestion_erasures
                (erasure_id, tenant_id, session_id, asset_id, idempotency_key, state,
                 attempts, lease_owner, lease_expires_at, requested_at, available_at, updated_at)
                VALUES (%s,%s,%s,%s,'postgres-erasure-retry-idem-0001','processing',
                        10,%s,%s::timestamptz,%s::timestamptz,%s::timestamptz,%s::timestamptz)""",
                (erasure_id, session["tenant_id"], session["session_id"], session["asset_id"],
                 worker_id, now, now, now, now),
            )

        self.assertTrue(self.repository.finish_erasure(
            session["tenant_id"], erasure_id, worker_id,
            completed=False, terminal=True, error_code="ASSET_ERASURE_CLEANUP_FAILED",
            now=now, retry_at=now,
        ))
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s::text, true)", (session["tenant_id"],))
            row = connection.execute(
                "SELECT state, last_error_code, completed_at FROM ingestion_erasures WHERE erasure_id=%s",
                (erasure_id,),
            ).fetchone()
        self.assertEqual(row, ("failed", "ASSET_ERASURE_CLEANUP_FAILED", None))


if __name__ == "__main__":
    unittest.main()


    def test_structured_transcript_source_loads_exact_revision_under_tenant_rls(self) -> None:
        import psycopg
        from voxpipe.structuring.postgres import StructuredExtractionSourceNotFound
        from voxpipe.workflows.structured import PostgresTranscriptSource

        tenant_a, tenant_b = str(uuid4()), str(uuid4())
        asset_id, transcript_id, segment_id = str(uuid4()), str(uuid4()), str(uuid4())
        now = self.now()
        self.repository.create_asset({
            "asset_id": asset_id, "tenant_id": tenant_a, "updated_at": now,
            "created_at": now, "content_type": "audio/wav", "size_bytes": 64,
            "sha256": "c" * 64,
        })
        with psycopg.connect(self.app_dsn) as connection:
            connection.execute("SELECT set_config('voxpipe.tenant_id', %s, true)", (tenant_a,))
            connection.execute(
                """INSERT INTO transcripts
                (tenant_id,transcript_id,asset_id,revision,language,text,provider,model,
                 model_version,audio_sha256,generated_at)
                VALUES (%s,%s,%s,1,'fa-IR','جلسه فروش فردا','fixture','local-model',
                        'sha256:model-test',%s,%s)""",
                (tenant_a, transcript_id, asset_id, "c" * 64, now),
            )
            connection.execute(
                """INSERT INTO transcript_segments
                (tenant_id,transcript_id,revision,segment_id,start_ms,end_ms,text)
                VALUES (%s,%s,1,%s,100,900,'جلسه فروش فردا')""",
                (tenant_a, transcript_id, segment_id),
            )
            connection.execute(
                """INSERT INTO transcript_words
                (tenant_id,transcript_id,revision,segment_id,word_index,start_ms,end_ms,text)
                VALUES (%s,%s,1,%s,0,100,350,'جلسه'),
                       (%s,%s,1,%s,1,360,600,'فروش'),
                       (%s,%s,1,%s,2,610,900,'فردا')""",
                (tenant_a, transcript_id, segment_id,
                 tenant_a, transcript_id, segment_id,
                 tenant_a, transcript_id, segment_id),
            )

        source = PostgresTranscriptSource(self.app_dsn)
        request = source.load(tenant_a, asset_id, transcript_id, 1)
        self.assertEqual(request.document_id, asset_id)
        self.assertEqual(request.asset_id, asset_id)
        self.assertEqual(request.transcript_id, transcript_id)
        self.assertEqual(request.transcript_revision, 1)
        self.assertEqual(request.transcript_segments, {segment_id: "جلسه فروش فردا"})
        self.assertEqual([word.text for word in request.transcript_words[segment_id]], ["جلسه", "فروش", "فردا"])
        with self.assertRaises(StructuredExtractionSourceNotFound):
            source.load(tenant_b, asset_id, transcript_id, 1)


    def test_workflow_admission_budget_is_tenant_scoped_idempotent_and_released(self) -> None:
        tenant_id = str(uuid4())
        other_tenant_id = str(uuid4())
        repository = PostgresWorkflowRepository(
            self.app_dsn, max_active_workflows_per_tenant=1,
        )
        workflow_id = str(uuid4())
        step_id = str(uuid4())
        step = WorkflowStepSpec(
            step_id, "capacity.noop", {"fixture": "synthetic"}, max_attempts=1,
        )
        created = repository.create_workflow(
            tenant_id, workflow_id, "capacity-test", "1.0.0",
            "capacity-idempotency-one", (step,),
        )
        replay = repository.create_workflow(
            tenant_id, workflow_id, "capacity-test", "1.0.0",
            "capacity-idempotency-one", (step,),
        )
        self.assertEqual(replay["workflow"]["workflow_id"], created["workflow"]["workflow_id"])

        with self.assertRaises(WorkflowCapacityExceeded) as raised:
            repository.create_workflow(
                tenant_id, str(uuid4()), "capacity-test", "1.0.0",
                "capacity-idempotency-two",
                (WorkflowStepSpec(str(uuid4()), "capacity.noop", {"fixture": "synthetic"}, max_attempts=1),),
            )
        self.assertEqual(raised.exception.code, "WORKFLOW_CAPACITY_EXCEEDED")
        self.assertTrue(raised.exception.retryable)
        self.assertEqual(raised.exception.retry_after_seconds, 1)
        self.assertEqual(raised.exception.max_active_workflows_per_tenant, 1)

        other_repository = PostgresWorkflowRepository(
            self.app_dsn, max_active_workflows_per_tenant=1,
        )
        other_repository.create_workflow(
            other_tenant_id, str(uuid4()), "capacity-test", "1.0.0",
            "other-tenant-capacity-one",
            (WorkflowStepSpec(str(uuid4()), "capacity.noop", {"fixture": "synthetic"}, max_attempts=1),),
        )

        worker_id = str(uuid4())
        claim = repository.claim_next_ready_step(
            tenant_id, worker_id, lease_seconds=30, scan_limit=10,
        )
        self.assertIsNotNone(claim)
        repository.complete_step(
            tenant_id, workflow_id, step_id, worker_id,
            {"fixture": "synthetic", "completed": True},
        )
        accepted_after_completion = repository.create_workflow(
            tenant_id, str(uuid4()), "capacity-test", "1.0.0",
            "capacity-idempotency-three",
            (WorkflowStepSpec(str(uuid4()), "capacity.noop", {"fixture": "synthetic"}, max_attempts=1),),
        )
        self.assertEqual(accepted_after_completion["workflow"]["state"], "pending")

    def test_concurrent_workflow_admission_cannot_exceed_tenant_budget(self) -> None:
        tenant_id = str(uuid4())
        repository = PostgresWorkflowRepository(
            self.app_dsn, max_active_workflows_per_tenant=1,
        )

        def create(sequence: int) -> str:
            repository.create_workflow(
                tenant_id, str(uuid4()), "capacity-test", "1.0.0",
                f"concurrent-capacity-{sequence}",
                (WorkflowStepSpec(str(uuid4()), "capacity.noop", {"fixture": "synthetic"}, max_attempts=1),),
            )
            return "accepted"

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(create, index) for index in range(2)]
        outcomes = []
        for future in futures:
            try:
                outcomes.append(future.result())
            except WorkflowCapacityExceeded:
                outcomes.append("rejected")
        self.assertCountEqual(outcomes, ["accepted", "rejected"])


    def test_mixed_tenant_capacity_benchmark_completes_with_fair_claims_and_aggregate_metrics(self) -> None:
        manifest, _ = load_manifest(DEFAULT_MANIFEST)
        manifest = copy.deepcopy(manifest)
        manifest["workload"].update({
            "timeout_seconds": 120,
            "fairness_window_ms": 200,
            "max_total_workflows": 300,
            "max_workflows_per_tenant": 200,
        })
        manifest["tenants"] = [
            {
                "tenant_key": "ci-steady-a",
                "workflows": 40,
                "stage_mix": {
                    "ingestion": 10, "transcription": 10,
                    "extraction": 10, "retrieval": 10,
                },
            },
            {
                "tenant_key": "ci-steady-b",
                "workflows": 40,
                "stage_mix": {
                    "ingestion": 10, "transcription": 10,
                    "extraction": 10, "retrieval": 10,
                },
            },
            {
                "tenant_key": "ci-noisy-neighbor",
                "workflows": 160,
                "stage_mix": {
                    "ingestion": 40, "transcription": 40,
                    "extraction": 40, "retrieval": 40,
                },
            },
        ]
        result = run_benchmark(manifest, self.app_dsn)
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["metrics"]["completed"], 240)
        self.assertEqual(result["metrics"]["claimed_unique"], 240)
        self.assertEqual(result["metrics"]["errors"], {})
        self.assertGreater(result["fairness"]["jain_index"], 0.5)
        self.assertEqual(set(result["per_stage"]), {
            "ingestion", "transcription", "extraction", "retrieval",
        })
        for stage in result["per_stage"].values():
            self.assertEqual(stage["completed"], stage["enqueued"])
            self.assertIsNotNone(stage["queue_wait_ms"]["p95"])
            self.assertIsNotNone(stage["simulated_provider_time_ms"]["p95"])
            self.assertIsNotNone(stage["end_to_end_ms"]["p95"])
        for tenant in result["per_tenant"].values():
            self.assertEqual(tenant["completed"], tenant["enqueued"])
        self.assertLessEqual(
            result["resource_usage"]["tracked_task_metadata_entries"],
            result["resource_usage"]["max_total_workflows"],
        )
        serialized = json.dumps(result, sort_keys=True)
        self.assertNotIn(self.app_dsn, serialized)
        self.assertNotIn("audio_bytes", serialized)
        self.assertNotIn("transcript_text", serialized)

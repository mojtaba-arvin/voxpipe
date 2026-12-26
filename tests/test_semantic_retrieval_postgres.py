"""PostgreSQL integration tests for immutable, tenant-scoped retrieval generations."""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.sql import Identifier, SQL
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from voxpipe.ingestion import PostgresIngestionRepository, apply_migrations
from voxpipe.retrieval.hybrid import SearchCandidate
from voxpipe.retrieval.local_embeddings import LocalSentenceTransformerEmbeddingAdapter
from voxpipe.retrieval.ports import Embedding, EntityFilter, RetrievalFilters
from voxpipe.retrieval.postgres import PostgresSemanticSearchAdapter

ADMIN_DSN = os.environ.get("VOXPIPE_TEST_POSTGRES_ADMIN_DSN")
APP_DSN = os.environ.get(
    "VOXPIPE_TEST_POSTGRES_APP_DSN",
    "postgresql://voxpipe_app:voxpipe_app@localhost:5432/voxpipe_test",
)
MODEL = "test-multilingual-embedding"
MODEL_VERSION = "test-v1"
CONFIG_SHA = "0" * 64


@unittest.skipUnless(ADMIN_DSN, "disposable PostgreSQL integration DSN is not configured")
class PgvectorGenerationIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apply_migrations(ADMIN_DSN)
        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='voxpipe_app') THEN CREATE ROLE voxpipe_app LOGIN PASSWORD 'voxpipe_app'; END IF; END $$"
            )
            connection.execute("GRANT SELECT ON transcripts, transcript_segments, structured_extractions TO voxpipe_app")
            connection.execute(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON transcript_segment_embeddings TO voxpipe_app"
            )
            connection.execute(
                """GRANT SELECT, INSERT, UPDATE, DELETE ON
                   retrieval_index_generations, retrieval_index_generation_segments,
                   retrieval_index_active_generations TO voxpipe_app"""
            )

    def setUp(self):
        self.tenant = str(uuid4())
        self.asset = str(uuid4())
        self.transcript = str(uuid4())
        self.segment_a = str(uuid4())
        self.segment_b = str(uuid4())
        self.adapter = PostgresSemanticSearchAdapter(APP_DSN, model=MODEL, model_version=MODEL_VERSION)
        self.text_a = "جلسه بودجه و تصمیم‌های مالی"
        self.text_b = "گزارش فروش و برنامه بازاریابی"
        self.candidate_a = SearchCandidate(
            self.transcript, 1, self.asset, self.segment_a, 0, 1500, self.text_a, "fa-IR"
        )
        self.candidate_b = SearchCandidate(
            self.transcript, 1, self.asset, self.segment_b, 1500, 3000, self.text_b, "fa-IR"
        )
        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                "INSERT INTO audio_assets(asset_id,tenant_id,payload) VALUES (%s,%s,%s)",
                (self.asset, self.tenant, Jsonb({"source": "integration-test"})),
            )
            connection.execute(
                """INSERT INTO transcripts(transcript_id,tenant_id,asset_id,revision,language,text,
                       provider,model,model_version,audio_sha256,generated_at)
                   VALUES (%s,%s,%s,1,'fa-IR',%s,'test','test','test-v1',%s,%s)""",
                (self.transcript, self.tenant, self.asset, self.text_a + " " + self.text_b,
                 "a" * 64, datetime.now(timezone.utc)),
            )
            connection.execute(
                """INSERT INTO transcript_segments(tenant_id,transcript_id,revision,segment_id,
                       start_ms,end_ms,text,confidence,speaker_id)
                   VALUES (%s,%s,1,%s,0,1500,%s,0.9,NULL),(%s,%s,1,%s,1500,3000,%s,0.9,NULL)""",
                (self.tenant, self.transcript, self.segment_a, self.text_a,
                 self.tenant, self.transcript, self.segment_b, self.text_b),
            )

    def vector(self, first, second):
        values = [0.0] * 384
        values[0], values[1] = first, second
        return Embedding(MODEL, MODEL_VERSION, 384, tuple(values))

    def build_generation(self, candidates=None, *, config_sha=CONFIG_SHA):
        candidates = candidates or (self.candidate_a, self.candidate_b)
        generation = self.adapter.begin_generation(
            self.tenant, self.transcript, 1, config_sha256=config_sha
        )
        for candidate, vector in zip(candidates, (self.vector(1, 0), self.vector(0, 1))):
            self.adapter.store_embedding(self.tenant, generation["generation_id"], candidate, vector)
        self.adapter.validate_generation(self.tenant, generation["generation_id"])
        self.adapter.activate_generation(self.tenant, generation["generation_id"])
        return generation["generation_id"]

    def search(self, tenant=None):
        tenant = tenant or self.tenant
        return self.adapter.search_similar(
            tenant, self.vector(.99, .01), filters=RetrievalFilters(tenant, language="fa-IR"), limit=10
        )

    def test_migration_backfills_only_complete_legacy_generations(self):
        schema = f"voxpipe_backfill_{uuid4().hex}"
        backfill_dsn = make_conninfo(ADMIN_DSN, options=f"-c search_path={schema},public")
        migrations = Path(__file__).resolve().parents[1] / "migrations" / "postgres"
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            connection.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public")
            connection.execute(SQL("CREATE SCHEMA {}").format(Identifier(schema)))

        try:
            with tempfile.TemporaryDirectory() as base_dir, tempfile.TemporaryDirectory() as generation_dir:
                for migration in sorted(migrations.glob("[0-9][0-9][0-9][0-9]_*.sql")):
                    version = int(migration.name.split("_", 1)[0])
                    if version <= 20:
                        shutil.copy2(migration, Path(base_dir) / migration.name)
                generation_migration = migrations / "0021_immutable_retrieval_index_generations.sql"
                shutil.copy2(generation_migration, Path(generation_dir) / generation_migration.name)
                apply_migrations(backfill_dsn, base_dir)

                tenant, complete_asset, partial_asset = str(uuid4()), str(uuid4()), str(uuid4())
                complete_transcript, partial_transcript = str(uuid4()), str(uuid4())
                complete_segments = [(str(uuid4()), "legacy segment one"), (str(uuid4()), "legacy segment two")]
                partial_segments = [(str(uuid4()), "partial legacy segment one"), (str(uuid4()), "partial legacy segment two")]
                model, version = "legacy-local-model", "sha256:legacy-model-v1"
                vector = "[" + ",".join(["1.0"] + ["0.0"] * 383) + "]"
                with psycopg.connect(backfill_dsn) as connection:
                    connection.execute(
                        "INSERT INTO audio_assets(asset_id,tenant_id,payload) VALUES (%s,%s,%s),(%s,%s,%s)",
                        (complete_asset, tenant, Jsonb({"test": "complete"}), partial_asset, tenant, Jsonb({"test": "partial"})),
                    )
                    for transcript_id, asset_id, segments in (
                        (complete_transcript, complete_asset, complete_segments),
                        (partial_transcript, partial_asset, partial_segments),
                    ):
                        connection.execute(
                            """INSERT INTO transcripts(transcript_id,tenant_id,asset_id,revision,language,text,
                                   provider,model,model_version,audio_sha256,generated_at)
                               VALUES (%s,%s,%s,1,'en-US','legacy transcript','test','test','v1',%s,%s)""",
                            (transcript_id, tenant, asset_id, "b" * 64, datetime.now(timezone.utc)),
                        )
                        connection.cursor().executemany(
                            """INSERT INTO transcript_segments(tenant_id,transcript_id,revision,segment_id,
                                   start_ms,end_ms,text,confidence,speaker_id)
                               VALUES (%s,%s,1,%s,%s,%s,%s,0.9,NULL)""",
                            [
                                (tenant, transcript_id, segment_id, index * 1000, (index + 1) * 1000, text)
                                for index, (segment_id, text) in enumerate(segments)
                            ],
                        )
                    legacy_rows = [
                        (tenant, complete_transcript, segment_id, text)
                        for segment_id, text in complete_segments
                    ] + [
                        (tenant, partial_transcript, partial_segments[0][0], partial_segments[0][1])
                    ]
                    connection.cursor().executemany(
                        """INSERT INTO transcript_segment_embeddings(
                               tenant_id,transcript_id,revision,segment_id,embedding_model,embedding_version,
                               embedding,source_text_sha256)
                           VALUES (%s,%s,1,%s,%s,%s,%s::vector,%s)""",
                        [
                            (row_tenant, transcript_id, segment_id, model, version, vector,
                             hashlib.sha256(text.encode("utf-8")).hexdigest())
                            for row_tenant, transcript_id, segment_id, text in legacy_rows
                        ],
                    )

                apply_migrations(backfill_dsn, generation_dir)
                with psycopg.connect(backfill_dsn, row_factory=dict_row) as connection:
                    complete = connection.execute(
                        """SELECT generation_id,state,expected_segment_count,embedding_provider
                           FROM retrieval_index_generations
                           WHERE tenant_id=%s AND transcript_id=%s""",
                        (tenant, complete_transcript),
                    ).fetchone()
                    partial_count = connection.execute(
                        """SELECT count(*) FROM retrieval_index_generations
                           WHERE tenant_id=%s AND transcript_id=%s""",
                        (tenant, partial_transcript),
                    ).fetchone()["count"]
                    copied_vectors = connection.execute(
                        """SELECT count(*) FROM retrieval_index_generation_segments
                           WHERE tenant_id=%s AND generation_id=%s""",
                        (tenant, complete["generation_id"]),
                    ).fetchone()["count"]
                self.assertEqual(complete["state"], "active")
                self.assertEqual(complete["expected_segment_count"], 2)
                self.assertEqual(complete["embedding_provider"], "local-sentence-transformers")
                self.assertEqual(copied_vectors, 2)
                self.assertEqual(partial_count, 0)

                adapter = PostgresSemanticSearchAdapter(backfill_dsn, model=model, model_version=version)
                verified = adapter.validate_generation(tenant, str(complete["generation_id"]))
                self.assertEqual(verified["state"], "active")
                query = Embedding(model, version, 384, tuple([1.0] + [0.0] * 383))
                complete_results = adapter.search_similar(
                    tenant, query, filters=RetrievalFilters(tenant, transcript_id=complete_transcript), limit=10
                )
                partial_results = adapter.search_similar(
                    tenant, query, filters=RetrievalFilters(tenant, transcript_id=partial_transcript), limit=10
                )
                self.assertEqual({item.segment_id for item in complete_results}, {row[0] for row in complete_segments})
                self.assertEqual({item.generation_id for item in complete_results}, {str(complete["generation_id"])})
                self.assertEqual(partial_results, ())
        finally:
            with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
                connection.execute(SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(Identifier(schema)))

    def test_store_and_search_are_tenant_and_source_filtered(self):
        generation_id = self.build_generation()
        results = self.search()
        self.assertEqual([item.segment_id for item in results], [self.segment_a, self.segment_b])
        self.assertEqual({item.generation_id for item in results}, {generation_id})
        state = self.adapter.generation_state(self.tenant, generation_id)
        self.assertEqual(state["resource_metadata"]["segment_count"], 2)
        self.assertEqual(state["resource_metadata"]["vector_dimension"], 384)
        self.assertTrue(state["quality_metadata"]["source_snapshot_verified"])
        self.assertEqual(state["quality_metadata"]["vector_coverage"], 1.0)
        same = self.adapter.begin_generation(
            self.tenant, self.transcript, 1, config_sha256=CONFIG_SHA
        )
        self.assertEqual(same["generation_id"], generation_id)
        self.assertEqual(same["state"], "active")
        other_tenant = str(uuid4())
        self.assertEqual(self.search(other_tenant), ())

    def test_local_query_and_document_embeddings_round_trip_through_pgvector(self):
        class FakeSentenceEncoder:
            def get_sentence_embedding_dimension(self):
                return 384

            def encode(self, texts, **kwargs):
                text = texts[0]
                values = [0.0] * 384
                values[0] = 1.0 if "جلسه بودجه" in text else 0.0
                values[1] = 1.0 if "گزارش فروش" in text else 0.0
                return [values]

        embeddings = LocalSentenceTransformerEmbeddingAdapter(
            "/preprovisioned/test-model", model=MODEL, model_version=MODEL_VERSION,
            dimensions=384, query_prefix="query: ", document_prefix="passage: ",
            encoder=FakeSentenceEncoder(),
        )
        generation = self.adapter.begin_generation(
            self.tenant, self.transcript, 1, config_sha256=CONFIG_SHA
        )
        for candidate in (self.candidate_a, self.candidate_b):
            document = embeddings.embed_document(candidate.text)
            self.adapter.store_embedding(self.tenant, generation["generation_id"], candidate, document)
        query = embeddings.embed_query("جلسه بودجه")
        self.adapter.validate_generation(self.tenant, generation["generation_id"])
        self.adapter.activate_generation(self.tenant, generation["generation_id"])
        results = self.adapter.search_similar(
            self.tenant, query, filters=RetrievalFilters(self.tenant, language="fa-IR"), limit=10
        )
        self.assertEqual([item.segment_id for item in results], [self.segment_a, self.segment_b])
        self.assertEqual(query.model_version, MODEL_VERSION)

    def test_store_rejects_stale_source_text_and_wrong_embedding_version(self):
        generation = self.adapter.begin_generation(
            self.tenant, self.transcript, 1, config_sha256=CONFIG_SHA
        )
        self.adapter.store_embedding(self.tenant, generation["generation_id"], self.candidate_a, self.vector(1, 0))
        altered = SearchCandidate(
            self.transcript, 1, self.asset, self.segment_a, 0, 1500, "متن تغییر کرده", "fa-IR"
        )
        with self.assertRaises(ValueError):
            self.adapter.store_embedding(self.tenant, generation["generation_id"], altered, self.vector(1, 0))
        with self.assertRaises(ValueError):
            self.adapter.store_embedding(
                self.tenant, generation["generation_id"], self.candidate_a,
                Embedding(MODEL, "wrong-version", 384, tuple([0.0] * 384)),
            )

    def test_zero_vectors_are_rejected_and_tenant_uuid_is_canonicalized(self):
        with self.assertRaises(ValueError):
            self.adapter.search_similar(
                self.tenant, self.vector(0, 0), filters=RetrievalFilters(self.tenant), limit=5
            )
        self.assertEqual(self.search(self.tenant.upper()), ())

    def test_entity_filter_matches_claim_attributes_and_segment_level_evidence(self):
        generation_id = self.build_generation()
        entity_a, entity_b = str(uuid4()), str(uuid4())
        def evidence(segment_id, start_ms, end_ms, quote):
            return {
                "segment_id": segment_id, "start_ms": start_ms, "end_ms": end_ms,
                "quote": quote, "start_char": 0, "end_char": len(quote),
            }
        document_id = str(uuid4())
        result = {
            "schema_version": "1.0.0",
            "document_id": document_id, "asset_id": self.asset,
            "transcript_id": self.transcript, "transcript_revision": 1,
            "provenance": {
                "provider": "test-provider", "model": "test-model",
                "model_version": "test-v1", "prompt_version": "test-prompt-v1",
                "schema_version": "1.0.0", "extracted_at": datetime.now(timezone.utc).isoformat(),
            },
            "entities": [
                {"claim_id": entity_a, "value": {"name": "بودجه", "entity_type": "topic",
                    "aliases": ["finance"], "description": "برنامه مالی"},
                 "evidence": [evidence(self.segment_a, 0, 1500, self.text_a)], "confidence": 0.99},
                {"claim_id": entity_b, "value": {"name": "فروش", "entity_type": "metric",
                    "aliases": ["sales"], "description": "شاخص درآمد"},
                 "evidence": [evidence(self.segment_b, 1500, 3000, self.text_b)], "confidence": 0.98},
            ],
            "events": [], "topics": [], "relations": [], "action_items": [],
        }
        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                """INSERT INTO structured_extractions(
                       tenant_id,extraction_id,document_id,asset_id,transcript_id,
                       transcript_revision,idempotency_key,result)
                   VALUES (%s,%s,%s,%s,%s,1,%s,%s)""",
                (self.tenant, str(uuid4()), document_id, self.asset, self.transcript,
                 "entity-filter-" + str(uuid4()), Jsonb(result)),
            )
        by_id = self.adapter.search_similar(
            self.tenant, self.vector(0, 1),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(entity_ids=(entity_a,))),
            limit=1,
        )
        self.assertEqual([item.segment_id for item in by_id], [self.segment_a])
        by_type = self.adapter.search_similar(
            self.tenant, self.vector(1, 0),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(entity_types=("metric",))),
            limit=1,
        )
        self.assertEqual([item.segment_id for item in by_type], [self.segment_b])
        by_name = self.adapter.search_similar(
            self.tenant, self.vector(0, 1),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(names=("بودجه",))),
            limit=1,
        )
        self.assertEqual([item.segment_id for item in by_name], [self.segment_a])
        by_alias = self.adapter.search_similar(
            self.tenant, self.vector(1, 0),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(aliases=("sales",))),
            limit=1,
        )
        self.assertEqual([item.segment_id for item in by_alias], [self.segment_b])
        self.assertEqual({item.generation_id for item in by_alias}, {generation_id})
        self.assertEqual(self.adapter.search_similar(
            self.tenant, self.vector(1, 0),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(
                entity_ids=(entity_a,), entity_types=("metric",),
            )), limit=5,
        ), ())

        lexical = PostgresIngestionRepository(APP_DSN)
        lexical_rows = lexical.search_transcript_segments(
            self.tenant, "گزارش", entity_filter=EntityFilter(entity_ids=(entity_b,)),
            active_generation_only=True, limit=5,
        )
        self.assertEqual([str(row["segment_id"]) for row in lexical_rows], [self.segment_b])
        self.assertEqual(str(lexical_rows[0]["generation_id"]), generation_id)
        self.assertEqual(str(lexical_rows[0]["transcript_id"]), self.transcript)

        other_tenant = str(uuid4())
        self.assertEqual(self.adapter.search_similar(
            other_tenant, self.vector(0, 1),
            filters=RetrievalFilters(other_tenant, entity_filter=EntityFilter(entity_ids=(entity_b,))),
            limit=5,
        ), ())
        self.assertEqual(lexical.search_transcript_segments(
            other_tenant, "گزارش", entity_filter=EntityFilter(entity_ids=(entity_b,)),
            active_generation_only=True, limit=5,
        ), [])

        newer_result = dict(result)
        newer_result["entities"] = [result["entities"][1]]
        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                """INSERT INTO structured_extractions(
                       tenant_id,extraction_id,document_id,asset_id,transcript_id,
                       transcript_revision,idempotency_key,result,created_at)
                   VALUES (%s,%s,%s,%s,%s,1,%s,%s,now()+interval '1 second')""",
                (self.tenant, str(uuid4()), document_id, self.asset, self.transcript,
                 "entity-filter-latest-" + str(uuid4()), Jsonb(newer_result)),
            )
        self.assertEqual(self.adapter.search_similar(
            self.tenant, self.vector(1, 0),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(entity_ids=(entity_a,))),
            limit=5,
        ), ())
        self.assertEqual([item.segment_id for item in self.adapter.search_similar(
            self.tenant, self.vector(1, 0),
            filters=RetrievalFilters(self.tenant, entity_filter=EntityFilter(entity_ids=(entity_b,))),
            limit=5,
        )], [self.segment_b])

    def test_model_version_cleanup_erases_generation_and_vectors(self):
        generation_id = self.build_generation()
        self.assertEqual(self.adapter.delete_model_version(
            self.tenant, model=MODEL, model_version=MODEL_VERSION
        ), 1)
        self.assertEqual(self.search(), ())
        self.assertEqual(self.adapter.generation_state(self.tenant, generation_id)["state"], "erased")

    def test_incomplete_generation_is_not_visible_and_old_generation_stays_active(self):
        previous = self.build_generation()
        pending = self.adapter.begin_generation(
            self.tenant, self.transcript, 1, config_sha256="1" * 64
        )
        self.adapter.store_embedding(self.tenant, pending["generation_id"], self.candidate_a, self.vector(1, 0))
        with self.assertRaises(ValueError):
            self.adapter.validate_generation(self.tenant, pending["generation_id"])
        self.adapter.fail_generation(self.tenant, pending["generation_id"])
        self.assertEqual({item.generation_id for item in self.search()}, {previous})
        self.assertEqual(self.adapter.generation_state(self.tenant, pending["generation_id"])["state"], "failed")

    def test_activation_and_rollback_switch_generation_atomically(self):
        previous = self.build_generation()
        replacement = self.build_generation(config_sha="2" * 64)
        self.assertEqual({item.generation_id for item in self.search()}, {replacement})
        result = self.adapter.rollback_generation(self.tenant, replacement)
        self.assertEqual(result["generation_id"], previous)
        self.assertEqual({item.generation_id for item in self.search()}, {previous})
        repeated = self.adapter.rollback_generation(self.tenant, replacement)
        self.assertTrue(repeated["idempotent"])
        self.assertEqual(repeated["generation_id"], previous)

    def test_concurrent_activation_has_one_winner_and_no_cross_generation_visibility(self):
        previous = self.build_generation()
        candidates = (self.candidate_a, self.candidate_b)
        generations = [
            self.adapter.begin_generation(
                self.tenant, self.transcript, 1, config_sha256="3" * 64
            ),
            self.adapter.begin_generation(
                self.tenant, self.transcript, 1, config_sha256="4" * 64
            ),
        ]
        for generation in generations:
            for candidate, vector in zip(candidates, (self.vector(1, 0), self.vector(0, 1))):
                self.adapter.store_embedding(
                    self.tenant, generation["generation_id"], candidate, vector
                )
            self.adapter.validate_generation(self.tenant, generation["generation_id"])

        barrier = Barrier(2)

        def activate(generation):
            barrier.wait(timeout=5)
            try:
                return self.adapter.activate_generation(self.tenant, generation["generation_id"])
            except ValueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(activate, generations))
        winners = [outcome for outcome in outcomes if outcome is not None]
        self.assertEqual(len(winners), 1)
        active_ids = {item.generation_id for item in self.search()}
        self.assertEqual(active_ids, {winners[0]["generation_id"]})
        states = [
            self.adapter.generation_state(self.tenant, generation["generation_id"])["state"]
            for generation in generations
        ]
        self.assertEqual(states.count("active"), 1)
        self.assertEqual(states.count("validated"), 1)
        self.assertNotIn(previous, active_ids)

    def test_source_asset_erasure_invalidates_active_generation(self):
        generation_id = self.build_generation()
        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                "DELETE FROM audio_assets WHERE tenant_id=%s AND asset_id=%s", (self.tenant, self.asset)
            )
        state = self.adapter.generation_state(self.tenant, generation_id)
        self.assertEqual(state["state"], "invalidated")
        self.assertEqual(self.search(), ())
        self.assertFalse(self.adapter.has_indexed_segments(self.tenant))

    def test_retire_and_erase_are_idempotent_and_remove_query_visibility(self):
        generation_id = self.build_generation()
        self.adapter.retire_generation(self.tenant, generation_id)
        self.adapter.retire_generation(self.tenant, generation_id)
        self.assertEqual(self.search(), ())
        self.assertEqual(self.adapter.generation_state(self.tenant, generation_id)["state"], "retired")
        self.adapter.erase_generation(self.tenant, generation_id)
        repeated = self.adapter.erase_generation(self.tenant, generation_id)
        self.assertTrue(repeated["idempotent"])
        self.assertEqual(self.adapter.generation_state(self.tenant, generation_id)["state"], "erased")


if __name__ == "__main__":
    unittest.main()

"""PostgreSQL integration tests for immutable, tenant-scoped retrieval generations."""
from __future__ import annotations

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import datetime, timezone
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from voxpipe.ingestion import apply_migrations
from voxpipe.retrieval.hybrid import SearchCandidate
from voxpipe.retrieval.local_embeddings import LocalSentenceTransformerEmbeddingAdapter
from voxpipe.retrieval.ports import Embedding, RetrievalFilters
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
            connection.execute("GRANT SELECT ON transcripts, transcript_segments TO voxpipe_app")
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

    def test_entity_filter_fails_closed_until_entity_index_exists(self):
        with self.assertRaises(ValueError):
            self.adapter.search_similar(
                self.tenant, self.vector(1, 0),
                filters=RetrievalFilters(self.tenant, entity_ids=(str(uuid4()),)), limit=5
            )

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

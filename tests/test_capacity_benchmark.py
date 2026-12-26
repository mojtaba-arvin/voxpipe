"""Tests for the bounded multi-tenant capacity benchmark."""
from __future__ import annotations

import copy
import json
import os
import unittest
from unittest.mock import patch

from scripts.benchmark_capacity import (
    DEFAULT_MANIFEST,
    jain_fairness_index,
    load_manifest,
    run_benchmark,
    validate_manifest,
)

ADMIN_DSN = os.environ.get("VOXPIPE_TEST_POSTGRES_ADMIN_DSN")
APP_DSN = os.environ.get(
    "VOXPIPE_TEST_POSTGRES_APP_DSN",
    "postgresql://voxpipe_app:voxpipe_app@localhost:5432/voxpipe_test",
)


class CapacityBenchmarkManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest, _ = load_manifest(DEFAULT_MANIFEST)

    def test_versioned_manifest_and_schema_are_valid(self):
        self.assertEqual(self.manifest["schema_version"], "1.0.0")
        self.assertEqual(set(self.manifest["stage_profiles"]), {
            "ingestion", "transcription", "extraction", "retrieval",
        })

    def test_jain_fairness_index(self):
        self.assertEqual(jain_fairness_index([10, 10, 10]), 1.0)
        self.assertEqual(jain_fairness_index([10, 0]), 0.5)
        self.assertIsNone(jain_fairness_index([0, 0]))

    def test_global_workflow_budget_rejects_before_database_access(self):
        manifest = copy.deepcopy(self.manifest)
        manifest["workload"]["max_total_workflows"] = 100
        with patch("scripts.benchmark_capacity.collect_metadata") as metadata:
            with self.assertRaisesRegex(ValueError, "max_total_workflows"):
                run_benchmark(manifest, "postgresql://unused")
        metadata.assert_not_called()

    def test_per_tenant_budget_rejects_before_database_access(self):
        manifest = copy.deepcopy(self.manifest)
        manifest["workload"]["max_workflows_per_tenant"] = 100
        with patch("scripts.benchmark_capacity.collect_metadata") as metadata:
            with self.assertRaisesRegex(ValueError, "max_workflows_per_tenant"):
                run_benchmark(manifest, "postgresql://unused")
        metadata.assert_not_called()

    def test_stage_mix_must_cover_all_workflows(self):
        manifest = copy.deepcopy(self.manifest)
        manifest["tenants"][0]["stage_mix"]["retrieval"] -= 1
        with self.assertRaisesRegex(ValueError, "must sum"):
            validate_manifest(manifest)

    def test_manifest_contains_only_synthetic_workload_labels(self):
        encoded = json.dumps(self.manifest).casefold()
        for forbidden in ("audio_bytes", "transcript_text", "api_key", "customer_id"):
            self.assertNotIn(forbidden, encoded)


@unittest.skipUnless(ADMIN_DSN, "disposable PostgreSQL integration DSN is not configured")
class CapacityBenchmarkPostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from voxpipe.ingestion import apply_migrations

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

    def test_mixed_tenant_capacity_completes_with_fair_claims_and_aggregate_metrics(self):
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
        result = run_benchmark(manifest, APP_DSN)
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
        serialized = json.dumps(result, sort_keys=True)
        self.assertNotIn(APP_DSN, serialized)
        self.assertNotIn("audio_bytes", serialized)
        self.assertNotIn("transcript_text", serialized)


if __name__ == "__main__":
    unittest.main()

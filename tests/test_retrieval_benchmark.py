"""Contract and determinism tests for the PostgreSQL retrieval benchmark."""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

import jsonschema

from scripts.benchmark_retrieval import (
    calculate_stable_signature,
    deterministic_embedding,
    load_manifest,
    percentile,
    result_set_signature,
    validate_result,
)
from scripts.compare_retrieval_benchmarks import compare_results


class RetrievalBenchmarkTests(unittest.TestCase):
    def example_result(self):
        result = {
            "schema_version": "1.0.0",
            "benchmark_id": "voxpipe-retrieval-postgres-hybrid-v1",
            "commit_sha": "a" * 40,
            "run_id": "12345",
            "generated_at": "2026-12-26T00:00:00+00:00",
            "fixture": {
                "id": "synthetic-topics-v1",
                "dataset_class": "synthetic",
                "manifest_sha256": "b" * 64,
                "transcript_count": 8,
                "segment_count": 64,
                "query_count": 8,
            },
            "generation": {
                "provider": "benchmark-deterministic",
                "model": "voxpipe-deterministic-hash",
                "model_version": "sha256-token-bag-v1",
                "dimensions": 384,
                "initial_config_sha256": "c" * 64,
                "rebuild_config_sha256": "d" * 64,
                "generation_count": 16,
                "active_generation_count": 8,
                "retired_generation_count": 8,
                "segments_per_generation": 8,
                "total_embedding_rows": 128,
            },
            "environment": {
                "database_name": "voxpipe_test",
                "app_role": "voxpipe_app",
                "app_role_superuser": False,
                "app_role_bypassrls": False,
                "postgres_version": "16.6",
                "pgvector_version": "0.8.7",
                "python_version": "3.13.1",
                "platform": "Linux-test",
                "machine": "x86_64",
                "cpu_count": 4,
                "max_connections": "100",
                "shared_buffers": "128MB",
            },
            "performance": {
                "fixture_setup_ms": 12.0,
                "index_build_ms": 30.0,
                "index_rebuild_ms": 29.0,
                "search_query_count": 80,
                "search_p50_ms": 2.0,
                "search_p95_ms": 4.0,
                "search_p99_ms": 5.0,
                "search_throughput_qps": 100.0,
                "process_max_rss_bytes": 100000000,
            },
            "ranking_conformance": {
                "queries_total": 1,
                "queries_passed": 1,
                "top1_match_rate": 1.0,
                "generation_provenance_ok": True,
                "ranking_signature_sha256": "e" * 64,
                "per_query": [{
                    "query_id": "budget_forecast",
                    "result_count": 1,
                    "top1_match": True,
                    "generation_provenance_ok": True,
                    "ranking_sha256": "f" * 64,
                    "latency_p50_ms": 2.0,
                    "latency_p95_ms": 4.0,
                    "latency_p99_ms": 5.0,
                }],
            },
            "quality_metrics": {
                "status": "not_reported",
                "label_kind": None,
                "recall_at_k": None,
                "mrr": None,
                "ndcg_at_k": None,
                "reason": "No silver or human-judged qrels are supplied.",
            },
            "provenance": {
                "dataset_class": "synthetic",
                "aggregate_only": True,
                "contains_user_data": False,
                "human_assessor_required": False,
                "silver_qrels_available": False,
                "human_qrels_available": False,
            },
            "stable_signature": "",
            "limitations": ["Synthetic ranking conformance is not real-world relevance evidence."],
        }
        result["stable_signature"] = calculate_stable_signature(result)
        return result

    def test_manifest_is_versioned_synthetic_and_has_no_relevance_labels(self):
        manifest, digest = load_manifest()
        self.assertEqual(manifest["schema_version"], "1.0.0")
        self.assertEqual(manifest["fixture"]["type"], "synthetic")
        self.assertFalse(manifest["fixture"]["human_labels"])
        self.assertFalse(manifest["fixture"]["silver_labels"])
        self.assertEqual(len(manifest["queries"]), manifest["fixture"]["transcript_count"])
        self.assertIn("{query_id}", manifest["fixture"]["distractor_text_template"])
        self.assertEqual(len(digest), 64)

    def test_deterministic_embedding_is_case_stable_and_384_dimensional(self):
        first = deterministic_embedding(
            "Budget Forecast", model="hash", model_version="v1"
        )
        second = deterministic_embedding(
            "budget forecast", model="hash", model_version="v1"
        )
        self.assertEqual(first, second)
        self.assertEqual(first.dimensions, 384)
        self.assertTrue(any(value != 0 for value in first.values))

    def test_result_set_signature_ignores_database_tie_order(self):
        first = ["target:budget_forecast", "target:sales_pipeline", "target:roadmap_release"]
        second = list(reversed(first))
        self.assertEqual(result_set_signature(first), result_set_signature(second))
        self.assertNotEqual(
            result_set_signature(first),
            result_set_signature(first + ["target:finance_review"]),
        )

    def test_percentile_uses_nearest_rank(self):
        self.assertEqual(percentile([1, 2, 3, 4], 0.50), 2.0)
        self.assertEqual(percentile([1, 2, 3, 4], 0.95), 4.0)
        self.assertEqual(percentile([1, 2, 3, 4], 0.99), 4.0)

    def test_result_schema_is_valid_and_quality_metrics_are_not_reported(self):
        result = self.example_result()
        validate_result(result)
        self.assertEqual(result["quality_metrics"]["status"], "not_reported")
        self.assertIsNone(result["quality_metrics"]["recall_at_k"])
        self.assertIsNone(result["quality_metrics"]["mrr"])
        self.assertIsNone(result["quality_metrics"]["ndcg_at_k"])

    def test_stable_signature_ignores_timing_memory_and_timestamp(self):
        first = self.example_result()
        second = copy.deepcopy(first)
        second["generated_at"] = "2026-12-27T00:00:00+00:00"
        second["performance"]["search_p95_ms"] = 999.0
        second["performance"]["process_max_rss_bytes"] = 999999999
        second["ranking_conformance"]["per_query"][0]["latency_p99_ms"] = 999.0
        self.assertEqual(
            calculate_stable_signature(first),
            calculate_stable_signature(second),
        )

    def test_stable_signature_changes_when_ranking_changes(self):
        first = self.example_result()
        second = copy.deepcopy(first)
        second["ranking_conformance"]["per_query"][0]["ranking_sha256"] = "1" * 64
        second["stable_signature"] = calculate_stable_signature(second)
        self.assertNotEqual(first["stable_signature"], second["stable_signature"])

    def test_comparison_accepts_repeatable_rankings_and_ignores_performance_variance(self):
        first = self.example_result()
        second = copy.deepcopy(first)
        second["performance"]["search_p50_ms"] = 123.0
        second["stable_signature"] = calculate_stable_signature(second)
        comparison = compare_results(first, second)
        self.assertTrue(comparison["stable_signatures_match"])
        self.assertTrue(comparison["commit_matches"])
        self.assertTrue(comparison["fixture_matches"])
        self.assertFalse(comparison["performance_metrics_compared"])

    def test_result_schema_rejects_raw_query_or_segment_content(self):
        result = self.example_result()
        result["raw_queries"] = ["budget forecast"]
        schema = __import__("json").loads(
            (Path(__file__).resolve().parents[1] / "benchmarks/retrieval/results.schema.json")
            .read_text(encoding="utf-8")
        )
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(result, schema)


if __name__ == "__main__":
    unittest.main()

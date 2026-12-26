#!/usr/bin/env python3
"""Measure repeatable hybrid retrieval performance on a disposable synthetic PostgreSQL fixture.

The output contains aggregate metrics and stable hashes only. It is not a
relevance-quality or production-capacity benchmark.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import resource
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from voxpipe.ingestion.postgres import PostgresIngestionRepository
from voxpipe.retrieval.hybrid import HybridRetrievalService, SearchCandidate
from voxpipe.retrieval.normalization import normalize_persian_query
from voxpipe.retrieval.ports import Embedding, EntityFilter, RetrievalFilters
from voxpipe.retrieval.postgres import PostgresSemanticSearchAdapter


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "benchmarks" / "retrieval" / "manifest.json"
MANIFEST_SCHEMA = ROOT / "benchmarks" / "retrieval" / "manifest.schema.json"
RESULT_SCHEMA = ROOT / "benchmarks" / "retrieval" / "results.schema.json"
DIMENSIONS = 384
BENCHMARK_ID = "voxpipe-retrieval-postgres-hybrid-v1"


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def load_manifest(path: Path = DEFAULT_MANIFEST) -> tuple[dict, str]:
    import jsonschema

    manifest = json.loads(path.read_text(encoding="utf-8"))
    schema = json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(manifest, schema, format_checker=jsonschema.FormatChecker())
    if manifest["fixture"]["transcript_count"] != len(manifest["queries"]):
        raise ValueError("fixture transcript_count must equal the number of query fixtures")
    if manifest["fixture"]["segments_per_transcript"] < 2:
        raise ValueError("each synthetic transcript must include a target and distractor segments")
    if len({query["query_id"] for query in manifest["queries"]}) != len(manifest["queries"]):
        raise ValueError("query_id values must be unique")
    return manifest, _sha256(_canonical_json(manifest))


def result_set_signature(labels: list[str]) -> str:
    """Hash the canonical result set; top-1 correctness is asserted separately."""
    return _sha256(_canonical_json(sorted(labels)))


def percentile(values: list[float], quantile: float) -> float:
    """Return a nearest-rank percentile, avoiding interpolation ambiguity."""
    if not values:
        raise ValueError("percentile requires at least one observation")
    if not 0 < quantile <= 1:
        raise ValueError("quantile must be in (0, 1]")
    ordered = sorted(float(value) for value in values)
    rank = max(1, math.ceil(quantile * len(ordered)))
    return round(ordered[rank - 1], 3)


def deterministic_embedding(text: str, *, model: str, model_version: str) -> Embedding:
    """Create a stable 384-dimensional token-hash vector without external models."""
    tokens = re.findall(r"[\w]+", normalize_persian_query(text), flags=re.UNICODE)
    values = [0.0] * DIMENSIONS
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % DIMENSIONS
        values[index] += 1.0 if digest[4] & 1 else -1.0
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0:
        values[0] = 1.0
        norm = 1.0
    normalized = tuple(round(value / norm, 9) for value in values)
    return Embedding(model, model_version, DIMENSIONS, normalized)


class DeterministicHashEmbeddings:
    """Local-only synthetic embedding adapter used solely by this benchmark."""

    def __init__(self, model: str, model_version: str) -> None:
        self.model = model
        self.model_version = model_version

    def embed_query(self, text: str) -> Embedding:
        return deterministic_embedding(text, model=self.model, model_version=self.model_version)

    def embed_document(self, text: str) -> Embedding:
        return deterministic_embedding(text, model=self.model, model_version=self.model_version)


def _commit_sha() -> str:
    value = os.environ.get("GITHUB_SHA", "").strip()
    if not value:
        try:
            value = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            value = "unknown"
    return value if re.fullmatch(r"[0-9a-f]{40}", value) else "unknown"


def _database_metadata(admin_dsn: str, app_dsn: str) -> dict:
    import psycopg

    with psycopg.connect(admin_dsn) as connection:
        admin_row = connection.execute(
            """SELECT current_database(), current_setting('server_version'),
                      current_setting('max_connections'), current_setting('shared_buffers'),
                      (SELECT extversion FROM pg_extension WHERE extname='vector')"""
        ).fetchone()
    with psycopg.connect(app_dsn) as connection:
        app_row = connection.execute(
            """SELECT current_database(), current_user, role.rolsuper, role.rolbypassrls
               FROM pg_roles AS role WHERE role.rolname=current_user"""
        ).fetchone()
    database_name, postgres_version, max_connections, shared_buffers, pgvector_version = admin_row
    app_database, app_role, is_superuser, bypass_rls = app_row
    if database_name != app_database:
        raise ValueError("admin and application DSNs must target the same database")
    if not database_name.endswith(("_test", "_benchmark")):
        raise ValueError("database name must end in _test or _benchmark; use a dedicated disposable database")
    if is_superuser or bypass_rls:
        raise ValueError("application DSN must use a non-superuser role without BYPASSRLS")
    if not pgvector_version:
        raise ValueError("the pgvector extension must be installed before benchmarking")
    return {
        "database_name": database_name,
        "app_role": app_role,
        "app_role_superuser": bool(is_superuser),
        "app_role_bypassrls": bool(bypass_rls),
        "postgres_version": postgres_version,
        "pgvector_version": pgvector_version,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpu_count": os.cpu_count() or 1,
        "max_connections": max_connections,
        "shared_buffers": shared_buffers,
    }


def _process_max_rss_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Linux reports KiB; macOS reports bytes.
    return max(1, int(value if sys.platform == "darwin" else value * 1024))


def _build_fixture(admin_dsn: str, manifest: dict, tenant_id: str, namespace) -> dict:
    import psycopg
    from psycopg.types.json import Jsonb

    fixture = manifest["fixture"]
    now = datetime.now(timezone.utc)
    candidates_by_transcript: dict[str, list[SearchCandidate]] = {}
    segment_labels: dict[str, str] = {}
    transcript_ids: list[str] = []
    target_by_query: dict[str, str] = {}
    language = fixture["language"]
    segments_per_transcript = fixture["segments_per_transcript"]

    with psycopg.connect(admin_dsn) as connection:
        for query in manifest["queries"]:
            query_id = query["query_id"]
            transcript_id = str(uuid5(namespace, f"transcript:{query_id}"))
            asset_id = str(uuid5(namespace, f"asset:{query_id}"))
            document_id = str(uuid5(namespace, f"document:{query_id}"))
            claim_id = str(uuid5(namespace, f"claim:{query_id}"))
            extraction_id = str(uuid5(namespace, f"extraction:{query_id}"))
            transcript_ids.append(transcript_id)
            target_text = fixture["target_segment_text_template"].format(
                query=query["query"], query_id=query_id
            )
            segment_rows = []
            candidates = []
            target_segment_id = None
            for index in range(segments_per_transcript):
                if index == 0:
                    segment_id = str(uuid5(namespace, f"segment:{query_id}:target"))
                    text = target_text
                    label = query["expected_segment_label"]
                    target_segment_id = segment_id
                else:
                    segment_id = str(uuid5(namespace, f"segment:{query_id}:distractor:{index}"))
                    text = fixture["distractor_text_template"].format(index=index, query_id=query_id)
                    label = f"distractor:{query_id}:{index}"
                start_ms, end_ms = index * 1000, (index + 1) * 1000
                segment_rows.append((tenant_id, transcript_id, 1, segment_id, start_ms, end_ms, text, 0.99, None))
                candidate = SearchCandidate(
                    transcript_id, 1, asset_id, segment_id, start_ms, end_ms, text, language,
                    speaker_id=None,
                )
                candidates.append(candidate)
                segment_labels[segment_id] = label
            assert target_segment_id is not None
            target_by_query[query_id] = target_segment_id
            candidates_by_transcript[transcript_id] = candidates
            transcript_text = " ".join(row[6] for row in segment_rows)
            audio_sha256 = _sha256(f"{fixture['id']}:{query_id}".encode("utf-8"))
            connection.execute(
                "INSERT INTO audio_assets(asset_id, tenant_id, payload) VALUES (%s,%s,%s)",
                (asset_id, tenant_id, Jsonb({
                    "source": "synthetic-retrieval-benchmark",
                    "fixture_id": fixture["id"],
                    "query_id": query_id,
                })),
            )
            connection.execute(
                """INSERT INTO transcripts(transcript_id,tenant_id,asset_id,revision,language,text,
                       provider,model,model_version,audio_sha256,generated_at)
                   VALUES (%s,%s,%s,1,%s,%s,'synthetic-benchmark','fixture','1.0.0',%s,%s)""",
                (transcript_id, tenant_id, asset_id, language, transcript_text, audio_sha256, now),
            )
            with connection.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO transcript_segments(tenant_id,transcript_id,revision,segment_id,
                           start_ms,end_ms,text,confidence,speaker_id)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    segment_rows,
                )
            result = {
                "schema_version": "1.0.0",
                "document_id": document_id,
                "asset_id": asset_id,
                "transcript_id": transcript_id,
                "transcript_revision": 1,
                "provenance": {
                    "provider": "synthetic-benchmark",
                    "model": "deterministic-fixture",
                    "model_version": "1.0.0",
                    "prompt_version": "retrieval-benchmark-v1",
                    "schema_version": "1.0.0",
                    "extracted_at": now.isoformat(),
                },
                "entities": [{
                    "claim_id": claim_id,
                    "value": {
                        "name": query["entity_name"],
                        "entity_type": "topic",
                        "aliases": query["aliases"],
                    },
                    "confidence": 0.99,
                    "evidence": [{
                        "segment_id": target_segment_id,
                        "start_char": 0,
                        "end_char": len(target_text),
                        "quote": target_text,
                        "start_ms": 0,
                        "end_ms": 1000,
                    }],
                }],
                "events": [],
                "topics": [],
                "relations": [],
                "action_items": [],
            }
            connection.execute(
                """INSERT INTO structured_extractions
                       (tenant_id,extraction_id,document_id,asset_id,transcript_id,transcript_revision,idempotency_key,result)
                   VALUES (%s,%s,%s,%s,%s,1,%s,%s)""",
                (
                    tenant_id, extraction_id, document_id, asset_id, transcript_id,
                    f"retrieval-benchmark:{tenant_id}:{query_id}", Jsonb(result),
                ),
            )
    return {
        "transcript_ids": transcript_ids,
        "candidates_by_transcript": candidates_by_transcript,
        "segment_labels": segment_labels,
        "target_by_query": target_by_query,
    }


def _build_generations(
    adapter: PostgresSemanticSearchAdapter,
    embeddings: DeterministicHashEmbeddings,
    tenant_id: str,
    fixture: dict,
    config_sha256: str,
) -> dict[str, str]:
    active_ids: dict[str, str] = {}
    for transcript_id in fixture["transcript_ids"]:
        generation = adapter.begin_generation(
            tenant_id, transcript_id, 1, config_sha256=config_sha256
        )
        if generation.get("reused"):
            raise RuntimeError("fresh synthetic tenant unexpectedly reused an index generation")
        generation_id = generation["generation_id"]
        for candidate in fixture["candidates_by_transcript"][transcript_id]:
            adapter.store_embedding(
                tenant_id, generation_id, candidate, embeddings.embed_document(candidate.text)
            )
        adapter.validate_generation(tenant_id, generation_id)
        activated = adapter.activate_generation(tenant_id, generation_id)
        if activated.get("state") != "active":
            raise RuntimeError("index generation did not become active")
        active_ids[transcript_id] = generation_id
    return active_ids


def _generation_counts(admin_dsn: str, tenant_id: str) -> dict[str, int]:
    import psycopg

    with psycopg.connect(admin_dsn) as connection:
        rows = connection.execute(
            """SELECT state, count(*) FROM retrieval_index_generations
               WHERE tenant_id=%s GROUP BY state""",
            (tenant_id,),
        ).fetchall()
    return {state: int(count) for state, count in rows}


def _run_search_workload(
    service: HybridRetrievalService,
    tenant_id: str,
    manifest: dict,
    fixture: dict,
    active_generation_ids: dict[str, str],
) -> tuple[dict, list[float], float]:
    queries = manifest["queries"]
    workload = manifest["workload"]
    def filters_for(query: dict) -> RetrievalFilters:
        entity_filter = dict(manifest["entity_filter"])
        entity_filter["names"] = [query["entity_name"]]
        entity_filter["aliases"] = query["aliases"]
        return RetrievalFilters(
            tenant_id=tenant_id,
            language=manifest["fixture"]["language"],
            entity_filter=EntityFilter.from_mapping(entity_filter),
        )

    for _ in range(workload["warmup_iterations"]):
        for query in queries:
            service.search(
                query["query"], filters=filters_for(query), limit=workload["limit"]
            )

    latencies: list[float] = []
    per_query_latencies: dict[str, list[float]] = {query["query_id"]: [] for query in queries}
    final_hits = {}
    wall_started = time.perf_counter()
    for _ in range(workload["measured_iterations"]):
        for query in queries:
            started = time.perf_counter_ns()
            hits = service.search(
                query["query"], filters=filters_for(query), limit=workload["limit"]
            )
            elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
            latencies.append(elapsed_ms)
            per_query_latencies[query["query_id"]].append(elapsed_ms)
            final_hits[query["query_id"]] = hits
    wall_seconds = max(time.perf_counter() - wall_started, 1e-9)

    per_query = []
    passed = 0
    top1_matches = 0
    provenance_ok = True
    for query in queries:
        query_id = query["query_id"]
        hits = final_hits[query_id]
        labels = [fixture["segment_labels"].get(hit.candidate.segment_id, "unknown") for hit in hits]
        expected = query["expected_segment_label"]
        top1_match = bool(labels and labels[0] == expected)
        query_provenance_ok = all(
            hit.candidate.generation_id == active_generation_ids.get(hit.candidate.transcript_id)
            for hit in hits
        ) and bool(hits)
        provenance_ok = provenance_ok and query_provenance_ok
        top1_matches += int(top1_match)
        passed += int(top1_match and query_provenance_ok)
        ranked_signature = result_set_signature(labels)
        values = per_query_latencies[query_id]
        per_query.append({
            "query_id": query_id,
            "result_count": len(hits),
            "top1_match": top1_match,
            "generation_provenance_ok": query_provenance_ok,
            "ranking_sha256": ranked_signature,
            "latency_p50_ms": percentile(values, 0.50),
            "latency_p95_ms": percentile(values, 0.95),
            "latency_p99_ms": percentile(values, 0.99),
        })
    ranking_signature = _sha256(_canonical_json([
        {
            "query_id": item["query_id"],
            "result_count": item["result_count"],
            "top1_match": item["top1_match"],
            "generation_provenance_ok": item["generation_provenance_ok"],
            "ranking_sha256": item["ranking_sha256"],
        }
        for item in per_query
    ]))
    return {
        "queries_total": len(queries),
        "queries_passed": passed,
        "top1_match_rate": round(top1_matches / len(queries), 6),
        "generation_provenance_ok": provenance_ok,
        "ranking_signature_sha256": ranking_signature,
        "per_query": per_query,
    }, latencies, wall_seconds


def stable_signature_payload(result: dict) -> dict:
    """Select deterministic contract fields; deliberately exclude timing and RSS."""
    return {
        "schema_version": result["schema_version"],
        "benchmark_id": result["benchmark_id"],
        "commit_sha": result["commit_sha"],
        "fixture": result["fixture"],
        "generation": result["generation"],
        "environment": result["environment"],
        "ranking_conformance": {
            "queries_total": result["ranking_conformance"]["queries_total"],
            "queries_passed": result["ranking_conformance"]["queries_passed"],
            "top1_match_rate": result["ranking_conformance"]["top1_match_rate"],
            "generation_provenance_ok": result["ranking_conformance"]["generation_provenance_ok"],
            "ranking_signature_sha256": result["ranking_conformance"]["ranking_signature_sha256"],
            "per_query": [
                {
                    key: item[key]
                    for key in (
                        "query_id", "result_count", "top1_match",
                        "generation_provenance_ok", "ranking_sha256",
                    )
                }
                for item in result["ranking_conformance"]["per_query"]
            ],
        },
    }


def calculate_stable_signature(result: dict) -> str:
    return _sha256(_canonical_json(stable_signature_payload(result)))


def validate_result(result: dict) -> None:
    import jsonschema

    schema = json.loads(RESULT_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(result, schema, format_checker=jsonschema.FormatChecker())
    if result["stable_signature"] != calculate_stable_signature(result):
        raise ValueError("stable_signature does not match deterministic benchmark fields")
    if result["quality_metrics"]["status"] != "not_reported":
        raise ValueError("synthetic conformance fixtures must not report relevance-quality metrics")


def run_benchmark(admin_dsn: str, app_dsn: str, manifest_path: Path = DEFAULT_MANIFEST) -> dict:
    manifest, manifest_sha256 = load_manifest(manifest_path)
    environment = _database_metadata(admin_dsn, app_dsn)
    tenant_id = str(uuid4())
    namespace = uuid5(NAMESPACE_URL, f"voxpipe-retrieval-benchmark:{manifest['fixture']['id']}:{manifest_sha256}")
    fixture_started = time.perf_counter_ns()
    fixture = _build_fixture(admin_dsn, manifest, tenant_id, namespace)
    fixture_setup_ms = (time.perf_counter_ns() - fixture_started) / 1_000_000

    embedding_config = manifest["embedding"]
    embeddings = DeterministicHashEmbeddings(
        embedding_config["model"], embedding_config["model_version"]
    )
    adapter = PostgresSemanticSearchAdapter(
        app_dsn,
        model=embedding_config["model"],
        model_version=embedding_config["model_version"],
        provider=embedding_config["provider"],
    )
    initial_config_sha = _sha256(_canonical_json({
        "manifest_sha256": manifest_sha256,
        "config_tag": manifest["index"]["initial_config_tag"],
    }))
    rebuild_config_sha = _sha256(_canonical_json({
        "manifest_sha256": manifest_sha256,
        "config_tag": manifest["index"]["rebuild_config_tag"],
    }))

    build_started = time.perf_counter_ns()
    _build_generations(adapter, embeddings, tenant_id, fixture, initial_config_sha)
    index_build_ms = (time.perf_counter_ns() - build_started) / 1_000_000

    rebuild_started = time.perf_counter_ns()
    active_generation_ids = _build_generations(
        adapter, embeddings, tenant_id, fixture, rebuild_config_sha
    )
    index_rebuild_ms = (time.perf_counter_ns() - rebuild_started) / 1_000_000

    state_counts = _generation_counts(admin_dsn, tenant_id)
    expected_transcripts = manifest["fixture"]["transcript_count"]
    if state_counts.get("active", 0) != expected_transcripts:
        raise RuntimeError("not every transcript has exactly one active retrieval generation")
    if state_counts.get("retired", 0) != expected_transcripts:
        raise RuntimeError("rebuild did not retire every previous retrieval generation")
    if sum(state_counts.values()) != expected_transcripts * 2:
        raise RuntimeError("unexpected retrieval generation count for the synthetic fixture")

    service = HybridRetrievalService(
        lexical=PostgresIngestionRepository(app_dsn),
        embeddings=embeddings,
        semantic=adapter,
        lexical_weight=1.0,
        semantic_weight=1.0,
    )
    ranking, latencies, wall_seconds = _run_search_workload(
        service, tenant_id, manifest, fixture, active_generation_ids
    )
    if not ranking["generation_provenance_ok"] or ranking["queries_passed"] != ranking["queries_total"]:
        raise RuntimeError("synthetic ranking or active-generation conformance failed")

    generation = {
        "provider": embedding_config["provider"],
        "model": embedding_config["model"],
        "model_version": embedding_config["model_version"],
        "dimensions": embedding_config["dimensions"],
        "initial_config_sha256": initial_config_sha,
        "rebuild_config_sha256": rebuild_config_sha,
        "generation_count": sum(state_counts.values()),
        "active_generation_count": state_counts.get("active", 0),
        "retired_generation_count": state_counts.get("retired", 0),
        "segments_per_generation": manifest["fixture"]["segments_per_transcript"],
        "total_embedding_rows": (
            manifest["fixture"]["transcript_count"]
            * manifest["fixture"]["segments_per_transcript"] * 2
        ),
    }
    result = {
        "schema_version": "1.0.0",
        "benchmark_id": BENCHMARK_ID,
        "commit_sha": _commit_sha(),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "fixture": {
            "id": manifest["fixture"]["id"],
            "dataset_class": "synthetic",
            "manifest_sha256": manifest_sha256,
            "transcript_count": manifest["fixture"]["transcript_count"],
            "segment_count": (
                manifest["fixture"]["transcript_count"]
                * manifest["fixture"]["segments_per_transcript"]
            ),
            "query_count": len(manifest["queries"]),
        },
        "generation": generation,
        "environment": environment,
        "performance": {
            "fixture_setup_ms": round(fixture_setup_ms, 3),
            "index_build_ms": round(index_build_ms, 3),
            "index_rebuild_ms": round(index_rebuild_ms, 3),
            "search_query_count": len(latencies),
            "search_p50_ms": percentile(latencies, 0.50),
            "search_p95_ms": percentile(latencies, 0.95),
            "search_p99_ms": percentile(latencies, 0.99),
            "search_throughput_qps": round(len(latencies) / wall_seconds, 3),
            "process_max_rss_bytes": _process_max_rss_bytes(),
        },
        "ranking_conformance": ranking,
        "quality_metrics": {
            "status": "not_reported",
            "label_kind": None,
            "recall_at_k": None,
            "mrr": None,
            "ndcg_at_k": None,
            "reason": (
                "The workload uses synthetic expected-result fixtures, not silver or human-judged "
                "relevance labels; ranking conformance is not real-world relevance evidence."
            ),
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
        "limitations": [
            "Synthetic exact-match fixtures validate ranking and entity-evidence conformance, not real-world relevance.",
            "Sequential single-client QPS is not concurrent throughput or production capacity evidence.",
            "Process max RSS excludes PostgreSQL server/container memory.",
            "Index build and rebuild timings apply only to the recorded PostgreSQL, pgvector and host environment.",
            "Recall@K, MRR and nDCG are omitted because no silver or human-judged qrels are supplied.",
        ],
    }
    result["stable_signature"] = calculate_stable_signature(result)
    validate_result(result)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=None,
                        help="write aggregate JSON to this path; stdout is used when omitted")
    parser.add_argument("--confirm-disposable", action="store_true",
                        help="acknowledge that both DSNs target a dedicated disposable database")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.confirm_disposable:
        print("pass --confirm-disposable only after verifying the database is disposable", file=sys.stderr)
        return 2
    admin_dsn = (
        os.environ.get("VOXPIPE_RETRIEVAL_BENCHMARK_ADMIN_DSN")
        or os.environ.get("VOXPIPE_TEST_POSTGRES_ADMIN_DSN")
        or ""
    ).strip()
    app_dsn = (
        os.environ.get("VOXPIPE_RETRIEVAL_BENCHMARK_APP_DSN")
        or os.environ.get("VOXPIPE_TEST_POSTGRES_APP_DSN")
        or ""
    ).strip()
    if not admin_dsn or not app_dsn:
        print(
            "set VOXPIPE_RETRIEVAL_BENCHMARK_ADMIN_DSN and "
            "VOXPIPE_RETRIEVAL_BENCHMARK_APP_DSN (or the disposable test DSNs)",
            file=sys.stderr,
        )
        return 2
    try:
        result = run_benchmark(admin_dsn, app_dsn, args.manifest)
        encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(encoded, encoding="utf-8")
        else:
            print(encoded, end="")
    except Exception as exc:
        print(f"retrieval benchmark failed: {type(exc).__name__}: {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

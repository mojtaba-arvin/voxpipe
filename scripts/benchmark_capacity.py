#!/usr/bin/env python3
"""Measure bounded multi-tenant workflow capacity using synthetic stage workloads.

This exercises the PostgreSQL workflow journal and a fair tenant-rotation
scheduler. Provider delays are simulated; no audio, transcript, hosted model,
or external provider is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import resource
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from voxpipe.workflows import PostgresWorkflowRepository, WorkflowStepSpec

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "benchmarks" / "capacity" / "manifest.json"
MANIFEST_SCHEMA = ROOT / "benchmarks" / "capacity" / "manifest.schema.json"
RESULT_SCHEMA = ROOT / "benchmarks" / "capacity" / "results.schema.json"
STAGES = ("ingestion", "transcription", "extraction", "retrieval")
BENCHMARK_ID = "voxpipe-multitenant-capacity-v1"


def canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def percentile(values: list[float], quantile: float) -> float | None:
    if not values:
        return None
    if not 0 < quantile <= 1:
        raise ValueError("quantile must be in (0, 1]")
    ordered = sorted(float(value) for value in values)
    rank = max(1, int(quantile * len(ordered) + 0.999999999))
    return round(ordered[min(rank, len(ordered)) - 1], 3)


def jain_fairness_index(values: list[int]) -> float | None:
    if not values or any(value < 0 for value in values) or sum(values) == 0:
        return None
    total = sum(values)
    squares = sum(value * value for value in values)
    return round((total * total) / (len(values) * squares), 6) if squares else None


def load_manifest(path: Path = DEFAULT_MANIFEST) -> tuple[dict[str, Any], str]:
    import jsonschema

    manifest = json.loads(path.read_text(encoding="utf-8"))
    schema = json.loads(MANIFEST_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(manifest, schema, format_checker=jsonschema.FormatChecker())
    validate_manifest(manifest)
    return manifest, sha256(canonical_json(manifest))


def validate_manifest(manifest: dict[str, Any]) -> None:
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1.0.0":
        raise ValueError("manifest schema_version must be 1.0.0")
    workload = manifest.get("workload")
    tenants = manifest.get("tenants")
    profiles = manifest.get("stage_profiles")
    if not isinstance(workload, dict) or not isinstance(tenants, list) or not isinstance(profiles, dict):
        raise ValueError("manifest requires workload, tenants and stage_profiles")
    if set(profiles) != set(STAGES):
        raise ValueError(f"stage_profiles must define exactly: {', '.join(STAGES)}")
    for name, value, minimum, maximum in (
        ("workers", workload.get("workers"), 1, 64),
        ("lease_seconds", workload.get("lease_seconds"), 3, 3600),
        ("scan_limit", workload.get("scan_limit"), 1, 1000),
        ("timeout_seconds", workload.get("timeout_seconds"), 1, 3600),
        ("poll_interval_ms", workload.get("poll_interval_ms"), 1, 10000),
        ("fairness_window_ms", workload.get("fairness_window_ms"), 10, 10000),
        ("max_total_workflows", workload.get("max_total_workflows"), 1, 100000),
        ("max_workflows_per_tenant", workload.get("max_workflows_per_tenant"), 1, 1000),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= maximum:
            raise ValueError(f"workload.{name} must be between {minimum} and {maximum}")
    if not 2 <= len(tenants) <= 16:
        raise ValueError("manifest must define between 2 and 16 synthetic tenants")
    keys: set[str] = set()
    total = 0
    for tenant in tenants:
        if not isinstance(tenant, dict):
            raise ValueError("each tenant profile must be an object")
        key = tenant.get("tenant_key")
        if not isinstance(key, str) or not key or len(key) > 32 or not key.replace("-", "").isalnum():
            raise ValueError("tenant_key must be a short synthetic identifier")
        if key in keys:
            raise ValueError("tenant_key values must be unique")
        keys.add(key)
        count = tenant.get("workflows")
        if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= workload["max_workflows_per_tenant"]:
            raise ValueError(f"tenant {key} exceeds max_workflows_per_tenant")
        mix = tenant.get("stage_mix")
        if not isinstance(mix, dict) or set(mix) != set(STAGES):
            raise ValueError(f"tenant {key} stage_mix must define exactly: {', '.join(STAGES)}")
        for stage, stage_count in mix.items():
            if isinstance(stage_count, bool) or not isinstance(stage_count, int) or stage_count < 0:
                raise ValueError(f"tenant {key} stage counts must be non-negative integers")
        if sum(mix.values()) != count:
            raise ValueError(f"tenant {key} stage_mix must sum to its workflow count")
        total += count
    if total > workload["max_total_workflows"]:
        raise ValueError("manifest exceeds max_total_workflows; refusing unbounded benchmark admission")
    for stage in STAGES:
        profile = profiles[stage]
        delay = profile.get("simulated_provider_delay_ms") if isinstance(profile, dict) else None
        if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not 0 <= delay <= 100:
            raise ValueError(f"stage_profiles.{stage}.simulated_provider_delay_ms must be between 0 and 100")


def collect_metadata(dsn: str) -> dict[str, Any]:
    import psycopg

    with psycopg.connect(dsn) as connection:
        row = connection.execute(
            """
            SELECT current_database(), current_user, current_setting('server_version'),
                   current_setting('max_connections'), current_setting('shared_buffers'),
                   role.rolsuper, role.rolbypassrls
            FROM pg_roles AS role WHERE role.rolname=current_user
            """
        ).fetchone()
    if row is None:
        raise ValueError("could not identify the PostgreSQL application role")
    database_name, app_role, version, max_connections, shared_buffers, is_superuser, bypass_rls = row
    if not database_name.endswith(("_test", "_benchmark")):
        raise ValueError("database name must end in _test or _benchmark; use a disposable database")
    if is_superuser or bypass_rls:
        raise ValueError("benchmark DSN must use a non-superuser application role without BYPASSRLS")
    try:
        memory_bytes = int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (AttributeError, OSError, TypeError, ValueError):
        memory_bytes = None
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "commit_sha": os.environ.get("GITHUB_SHA", "unknown"),
        "host": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "memory_bytes": memory_bytes,
        },
        "postgres": {
            "database_name": database_name,
            "app_role": app_role,
            "app_role_superuser": bool(is_superuser),
            "app_role_bypassrls": bool(bypass_rls),
            "version": version,
            "max_connections": max_connections,
            "shared_buffers": shared_buffers,
        },
        "dsn": "redacted",
    }


def _peak_rss_bytes() -> int:
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return max(1, int(value if sys.platform == "darwin" else value * 1024))


def _metric_summary(values: list[float]) -> dict[str, float | None]:
    return {
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "max": round(max(values), 3) if values else None,
    }


def run_benchmark(
    manifest: dict[str, Any],
    dsn: str,
    *,
    manifest_sha256: str | None = None,
) -> dict[str, Any]:
    """Run a bounded multi-tenant queue benchmark on a disposable PostgreSQL DB."""
    validate_manifest(manifest)
    metadata = collect_metadata(dsn)
    workload = manifest["workload"]
    tenants = manifest["tenants"]
    profiles = manifest["stage_profiles"]
    run_id = str(uuid4())
    tenant_ids = {item["tenant_key"]: str(uuid4()) for item in tenants}
    tenant_keys = [item["tenant_key"] for item in tenants]
    task_by_workflow: dict[str, dict[str, Any]] = {}
    enqueue_times: dict[str, float] = {}
    tenant_enqueued = Counter()
    stage_enqueued = Counter()
    setup_started = time.monotonic()
    repository = PostgresWorkflowRepository(
        dsn,
        max_active_workflows_per_tenant=workload["max_workflows_per_tenant"],
    )
    seed = int(manifest.get("seed", 20261226))
    rng = random.Random(seed)

    for tenant in tenants:
        tenant_key = tenant["tenant_key"]
        stage_list = [
            stage for stage in STAGES for _ in range(tenant["stage_mix"][stage])
        ]
        rng.shuffle(stage_list)
        for sequence, stage in enumerate(stage_list):
            workflow_id, step_id = str(uuid4()), str(uuid4())
            delay_ms = float(profiles[stage]["simulated_provider_delay_ms"])
            step = WorkflowStepSpec(
                step_id,
                f"capacity.{stage}",
                {
                    "benchmark_id": BENCHMARK_ID,
                    "run_id": run_id,
                    "stage": stage,
                    "sequence": sequence,
                },
                max_attempts=1,
            )
            repository.create_workflow(
                tenant_ids[tenant_key],
                workflow_id,
                f"capacity-{stage}",
                "1.0.0",
                f"{run_id}:{tenant_key}:{sequence}",
                (step,),
            )
            task_by_workflow[workflow_id] = {
                "tenant_key": tenant_key,
                "stage": stage,
                "step_id": step_id,
                "simulated_provider_delay_ms": delay_ms,
            }
            enqueue_times[workflow_id] = time.monotonic()
            tenant_enqueued[tenant_key] += 1
            stage_enqueued[stage] += 1
    setup_seconds = time.monotonic() - setup_started
    total_workflows = sum(tenant_enqueued.values())

    barrier = threading.Barrier(workload["workers"] + 1)
    stop_event = threading.Event()
    lock = threading.Lock()
    completed = 0
    errors: Counter[str] = Counter()
    claims: set[tuple[str, str, str]] = set()
    queue_wait_by_tenant: dict[str, list[float]] = {key: [] for key in tenant_keys}
    provider_time_by_tenant: dict[str, list[float]] = {key: [] for key in tenant_keys}
    end_to_end_by_tenant: dict[str, list[float]] = {key: [] for key in tenant_keys}
    queue_wait_by_stage: dict[str, list[float]] = {stage: [] for stage in STAGES}
    provider_time_by_stage: dict[str, list[float]] = {stage: [] for stage in STAGES}
    end_to_end_by_stage: dict[str, list[float]] = {stage: [] for stage in STAGES}
    queue_wait_all: list[float] = []
    provider_time_all: list[float] = []
    end_to_end_all: list[float] = []
    fairness_claims = Counter()
    claimed_count_by_tenant = Counter()
    claim_times_by_tenant: dict[str, list[float]] = {key: [] for key in tenant_keys}
    started_at = 0.0
    fairness_deadline = 0.0

    def worker(worker_number: int) -> None:
        nonlocal completed
        worker_id = str(uuid4())
        worker_repository = repository
        cursor = worker_number % len(tenant_keys)
        barrier.wait(timeout=30)
        while not stop_event.is_set():
            if time.monotonic() - started_at >= workload["timeout_seconds"]:
                with lock:
                    errors["worker_timeout"] += 1
                stop_event.set()
                return
            claim = None
            selected_tenant = None
            for offset in range(len(tenant_keys)):
                index = (cursor + offset) % len(tenant_keys)
                tenant_key = tenant_keys[index]
                try:
                    candidate = worker_repository.claim_next_ready_step(
                        tenant_ids[tenant_key],
                        worker_id,
                        lease_seconds=workload["lease_seconds"],
                        scan_limit=workload["scan_limit"],
                    )
                except Exception as exc:
                    with lock:
                        errors[type(exc).__name__] += 1
                    stop_event.set()
                    return
                if candidate is not None:
                    claim = candidate
                    selected_tenant = tenant_key
                    cursor = (index + 1) % len(tenant_keys)
                    break
            if claim is None:
                with lock:
                    if completed >= total_workflows:
                        return
                stop_event.wait(workload["poll_interval_ms"] / 1000)
                continue

            workflow_id = str(claim["workflow_id"])
            step_id = str(claim["step_id"])
            claimed_at = time.monotonic()
            task = task_by_workflow.get(workflow_id)
            if task is None or task["tenant_key"] != selected_tenant or task["step_id"] != step_id:
                with lock:
                    errors["unknown_or_cross_tenant_claim"] += 1
                stop_event.set()
                return
            tenant_key, stage = task["tenant_key"], task["stage"]
            queue_wait = max(0.0, (claimed_at - enqueue_times[workflow_id]) * 1000)
            with lock:
                claimed_count_by_tenant[tenant_key] += 1
                all_tenants_backlogged = all(
                    tenant_enqueued[key] - claimed_count_by_tenant[key] > 0
                    for key in tenant_keys
                )
                claim_times_by_tenant[tenant_key].append(claimed_at)
                if claimed_at <= fairness_deadline and all_tenants_backlogged:
                    fairness_claims[tenant_key] += 1
            provider_started = time.monotonic()
            time.sleep(task["simulated_provider_delay_ms"] / 1000)
            provider_time = (time.monotonic() - provider_started) * 1000
            try:
                worker_repository.complete_step(
                    tenant_ids[tenant_key],
                    workflow_id,
                    step_id,
                    worker_id,
                    {"benchmark_id": BENCHMARK_ID, "stage": stage},
                )
            except Exception as exc:
                with lock:
                    errors[type(exc).__name__] += 1
                stop_event.set()
                return
            finished_at = time.monotonic()
            end_to_end = max(0.0, (finished_at - enqueue_times[workflow_id]) * 1000)
            with lock:
                key = (tenant_key, workflow_id, step_id)
                if key in claims:
                    errors["duplicate_claim"] += 1
                    stop_event.set()
                    return
                claims.add(key)
                completed += 1
                queue_wait_all.append(queue_wait)
                provider_time_all.append(provider_time)
                end_to_end_all.append(end_to_end)
                queue_wait_by_tenant[tenant_key].append(queue_wait)
                provider_time_by_tenant[tenant_key].append(provider_time)
                end_to_end_by_tenant[tenant_key].append(end_to_end)
                queue_wait_by_stage[stage].append(queue_wait)
                provider_time_by_stage[stage].append(provider_time)
                end_to_end_by_stage[stage].append(end_to_end)

    threads = [
        threading.Thread(target=worker, args=(index,), daemon=True)
        for index in range(workload["workers"])
    ]
    for thread in threads:
        thread.start()
    started_at = time.monotonic()
    fairness_deadline = started_at + workload["fairness_window_ms"] / 1000
    barrier.wait(timeout=30)
    for thread in threads:
        thread.join(timeout=workload["timeout_seconds"] + 5)
    stop_event.set()
    for thread in threads:
        if thread.is_alive():
            errors["worker_join_timeout"] += 1

    elapsed = max(time.monotonic() - started_at, 0.000001)
    per_tenant: dict[str, Any] = {}
    for tenant_key in tenant_keys:
        claim_times = sorted(claim_times_by_tenant[tenant_key])
        gaps = [
            (claim_times[index] - claim_times[index - 1]) * 1000
            for index in range(1, len(claim_times))
        ]
        per_tenant[tenant_key] = {
            "enqueued": tenant_enqueued[tenant_key],
            "completed": len(queue_wait_by_tenant[tenant_key]),
            "claims_in_fairness_window": fairness_claims[tenant_key],
            "throughput_workflows_per_second": round(
                len(queue_wait_by_tenant[tenant_key]) / elapsed, 3
            ),
            "queue_wait_ms": _metric_summary(queue_wait_by_tenant[tenant_key]),
            "simulated_provider_time_ms": _metric_summary(provider_time_by_tenant[tenant_key]),
            "end_to_end_ms": _metric_summary(end_to_end_by_tenant[tenant_key]),
            "max_interclaim_gap_ms": round(max(gaps), 3) if gaps else None,
        }
    per_stage = {
        stage: {
            "enqueued": stage_enqueued[stage],
            "completed": len(queue_wait_by_stage[stage]),
            "queue_wait_ms": _metric_summary(queue_wait_by_stage[stage]),
            "simulated_provider_time_ms": _metric_summary(provider_time_by_stage[stage]),
            "end_to_end_ms": _metric_summary(end_to_end_by_stage[stage]),
        }
        for stage in STAGES
    }
    fairness_values = [fairness_claims[key] for key in tenant_keys]
    result = {
        "benchmark": BENCHMARK_ID,
        "schema_version": "1.0.0",
        "complete": completed == total_workflows and len(claims) == total_workflows and not errors,
        "manifest_sha256": manifest_sha256 or sha256(canonical_json(manifest)),
        "metadata": metadata,
        "workload": {
            "seed": seed,
            "workers": workload["workers"],
            "tenant_count": len(tenants),
            "total_workflows": total_workflows,
            "workflows_by_tenant": dict(tenant_enqueued),
            "stage_mix_by_tenant": {
                tenant["tenant_key"]: tenant["stage_mix"] for tenant in tenants
            },
            "fairness_window_ms": workload["fairness_window_ms"],
            "setup_seconds": round(setup_seconds, 6),
            "elapsed_seconds": round(elapsed, 6),
        },
        "metrics": {
            "completed": completed,
            "claimed_unique": len(claims),
            "throughput_workflows_per_second": round(completed / elapsed, 3),
            "failure_rate": round((total_workflows - completed) / total_workflows, 6),
            "queue_wait_ms": _metric_summary(queue_wait_all),
            "simulated_provider_time_ms": _metric_summary(provider_time_all),
            "end_to_end_ms": _metric_summary(end_to_end_all),
            "errors": dict(errors),
        },
        "fairness": {
            "jain_index": jain_fairness_index(fairness_values),
            "claims_in_window_by_tenant": dict(fairness_claims),
            "max_interclaim_gap_ms_by_tenant": {
                key: per_tenant[key]["max_interclaim_gap_ms"] for key in tenant_keys
            },
        },
        "per_tenant": per_tenant,
        "per_stage": per_stage,
        "resource_usage": {
            "peak_rss_bytes": _peak_rss_bytes(),
            "tracked_task_metadata_entries": len(task_by_workflow),
            "max_total_workflows": workload["max_total_workflows"],
            "max_workflows_per_tenant": workload["max_workflows_per_tenant"],
        },
        "limitations": [
            "Stage names and delays are synthetic; no hosted provider, audio or transcript is used.",
            "Simulated provider time is a controlled delay, not model inference or provider latency.",
            "The measured database path is the PostgreSQL workflow journal and tenant-scoped claim loop.",
            "Results apply only to the recorded runner, PostgreSQL configuration and manifest.",
            "Repository CI does not establish production capacity, deployment SLOs, backup RPO/RTO or customer traffic behavior.",
        ],
    }
    import jsonschema
    schema = json.loads(RESULT_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(result, schema)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--confirm-disposable", action="store_true",
                        help="required acknowledgement that the DSN targets a disposable database")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if not args.confirm_disposable:
        print("pass --confirm-disposable only after verifying the benchmark DSN is disposable", file=sys.stderr)
        return 2
    dsn = os.environ.get("VOXPIPE_CAPACITY_BENCHMARK_DSN", "").strip()
    if not dsn:
        print("Set VOXPIPE_CAPACITY_BENCHMARK_DSN to a disposable PostgreSQL application-role DSN.", file=sys.stderr)
        return 2
    try:
        manifest, manifest_digest = load_manifest(args.manifest)
        result = run_benchmark(manifest, dsn, manifest_sha256=manifest_digest)
    except Exception as exc:
        # Do not print exception text; database errors may contain connection details.
        print(f"capacity benchmark failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    output = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n", encoding="utf-8")
    print(output)
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

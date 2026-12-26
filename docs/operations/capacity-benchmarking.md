# Multi-tenant capacity benchmark

## Purpose and evidence boundary

The scripts/benchmark_capacity.py runner exercises the PostgreSQL workflow journal using tenant-scoped claims and a round-robin tenant scheduler. The manifest contains four workload stages: ingestion, transcription, extraction and retrieval. The noisy-neighbor profile has a larger backlog while the steady tenants remain active.

This is repository-owned capacity evidence, not a production benchmark:

- no hosted provider, paid API, private corpus, audio bytes or transcript text is used;
- stage delays are synthetic sleeps and must be reported as simulated_provider_time_ms, never as model/provider latency;
- the measured database path is the durable workflow journal and claim loop;
- output includes aggregate latency percentiles, throughput, per-tenant fairness, queue wait, per-stage measurements and host/PostgreSQL metadata;
- no output includes DSNs, tenant UUIDs, workflow IDs, payloads or customer data;
- CI runner measurements are regression evidence only. They do not establish a deployment SLO, production capacity, backup RPO/RTO or customer-traffic behavior.

## Reproducible workload

The checked-in benchmarks/capacity/manifest.json is versioned and validated by manifest.schema.json. It defines a fixed seed, worker count, bounded global and per-tenant workflow budgets, four stage mixes, and three synthetic tenant profiles. noisy-neighbor receives four times the queued work of either steady tenant; all tenants have the same stage proportions.

The workflow journal also enforces a real per-tenant active-workflow admission cap. The default is 1,000 pending, running or approval-waiting workflows per tenant; configure it with VOXPIPE_WORKFLOW_MAX_ACTIVE_PER_TENANT (1..100,000). Admission is serialized with a tenant-scoped PostgreSQL transaction advisory lock, idempotent replays remain available at capacity, and completed/failed/cancelled workflows release a slot. Overload raises the typed retryable WORKFLOW_CAPACITY_EXCEEDED error with a bounded retry-after hint. The benchmark manifest sets the cap explicitly so the noisy-neighbor profile cannot exceed it.

The benchmark also rejects a manifest that exceeds either harness admission budget before it opens a database connection. Tenant-scoped work is claimed in a deterministic round-robin order. The fairness window measures each tenant's claim share while the queues are simultaneously backlogged; Jain's fairness index is reported alongside per-tenant p95 queue wait and maximum inter-claim gap.

## Run locally

Use only a dedicated disposable PostgreSQL database that has the VoxPipe migrations and the voxpipe_app application role provisioned. The database name must end in _test or _benchmark, and the application role must not be a superuser or have BYPASSRLS.

~~~bash
export VOXPIPE_CAPACITY_BENCHMARK_DSN='postgresql://voxpipe_app:...@localhost:5432/voxpipe_test'
PYTHONPATH=src python scripts/benchmark_capacity.py \
  --confirm-disposable \
  --manifest benchmarks/capacity/manifest.json \
  --output eval/artifacts/ci/capacity-benchmark.json
~~~

The benchmark writes synthetic workflow rows and does not delete them. Use a throwaway database. Never point it at a production, staging, customer or shared database. The --confirm-disposable flag is an additional acknowledgement, not a substitute for checking the target database and role.

## Measurements

- queue_wait_ms: enqueue-to-first-claim p50/p95/p99/max.
- simulated_provider_time_ms: observed duration of the configured synthetic stage delay; it is not external provider time.
- end_to_end_ms: enqueue-to-durable-completion p50/p95/p99/max.
- throughput_workflows_per_second: completed journal workflows divided by measured worker elapsed time.
- fairness.jain_index: Jain's index over per-tenant claims during the fixed simultaneous-backlog window.
- per_tenant: completion, throughput, queue-wait, simulated stage delay, end-to-end and maximum inter-claim gap.
- per_stage: completion and latency summaries for ingestion, transcription, extraction and retrieval.
- resource_usage: process peak RSS and bounded in-memory task-metadata count.

Results conform to results.schema.json and include the manifest SHA-256, commit, runner metadata, PostgreSQL version/settings, and explicit limitations. Do not compare results across materially different runner or PostgreSQL configurations without recording those differences.

## Failure, cancellation, overload and recovery coverage

The capacity run itself uses successful synthetic journal tasks so its latency series is interpretable. The surrounding deterministic CI suite separately exercises failure and recovery paths:

- tests/test_workflow_orchestration.py covers bounded retries, retry exhaustion, cancellation fencing, tenant isolation, expired-lease reclaim, concurrent workers and duplicate-free draining.
- tests/test_workflow_runner.py covers retryable/permanent provider-handler failures, safe error redaction, transient repository outages and graceful shutdown.
- tests/test_ingestion_worker.py covers bounded retry/backoff, dead-lettering, stale-worker fencing and supervisor recovery.
- tests/test_streaming_protocol.py covers per-tenant concurrency/session caps, slow-consumer limits, cancellation/expiry cleanup, cleanup retries and bounded registry memory.

These tests prove repository behavior under their declared fixtures. They do not prove production provider availability, host capacity, external storage retention, or operator-owned backup and key-recovery guarantees.


## Latest verified main CI evidence — 2026-12-26

- Main commit: 4b8619cbb9241d6f2ecc7a002cb8e172e89961d5.
- Post-merge Validate run: https://github.com/mojtaba-arvin/voxpipe/actions/runs/51999094713.
- Aggregate artifact: capacity-benchmark-4b8619cbb9241d6f2ecc7a002cb8e172e89961d5 (artifact ID 17932091131; SHA-256 1b1e805b1da1406d6db2d22a68de84ccb73607a9c711417667a1a03d1d1ede54; GitHub retention through 2027-01-09).
- The ZIP was downloaded and read back; it contains only results.json and records the exact main commit, manifest digest, runner/PostgreSQL metadata and redacted DSN.
- Recorded synthetic result: 1,440/1,440 workflows completed; failure rate 0; Jain fairness index 1.0; 360 completed workflows per stage; throughput 39.465 workflows/second; peak process RSS 52,531,200 bytes; tracked task metadata 1,440 under the 5,000-workflow harness cap.
- The same post-merge Validate run passed the encrypted pgBackRest PITR restore and verification against the versioned Silo bucket. Runtime Integration and OCI security preflight also passed.
- These figures are CI regression evidence for the recorded synthetic manifest and runner only. They are not a production capacity, provider-latency or deployment SLO claim.

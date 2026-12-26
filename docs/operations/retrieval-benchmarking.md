# Hybrid retrieval benchmark

## Purpose

`scripts/benchmark_retrieval.py` measures the PostgreSQL-backed hybrid retrieval
path with a fixed, versioned synthetic fixture. It measures:

- Search latency (p50, p95 and p99) and sequential single-client queries/second.
- Initial immutable index-generation build time and replacement-generation rebuild time.
- Process maximum resident set size (RSS).
- Exact top-1 fixture conformance, entity-evidence filtering and active-generation provenance.

The workload uses the production `HybridRetrievalService`,
`PostgresIngestionRepository` and `PostgresSemanticSearchAdapter`. Its deterministic
hash embedding is a test adapter, not a production embedding model. It exercises
the lexical, vector, entity-filter and immutable-generation database paths without
downloading model weights or calling a remote provider.

## Safety and data handling

Use a dedicated disposable PostgreSQL database with the same schema migrations,
pgvector major version, application role and relevant connection settings as the
environment being studied. The script requires `--confirm-disposable`, verifies
that the database name ends in `_test` or `_benchmark`, and refuses an application
role with superuser or `BYPASSRLS` privileges.

Set:

- `VOXPIPE_RETRIEVAL_BENCHMARK_ADMIN_DSN`: privileged DSN used only to insert the
  synthetic fixture and read aggregate database metadata.
- `VOXPIPE_RETRIEVAL_BENCHMARK_APP_DSN`: non-superuser application-role DSN used
  for index generation and retrieval queries.

The database must already be migrated and the `voxpipe_app` role must have its
normal grants. The runner does not apply migrations, alter roles, delete rows or
clean up the generated tenant. Each run creates a fresh synthetic tenant and
retains its fixture rows in the disposable database for inspection. Never point
either DSN at production or a shared development database.

The JSON output is aggregate-only: it contains no transcript text, raw queries,
tenant IDs, asset IDs, transcript IDs or segment IDs. It includes stable hashes,
counts, timings, generation configuration and environment metadata. CI archives
the two aggregate runs and their comparison as an artifact for 14 days.

## Run

After provisioning a dedicated scratch database and its schema/grants:

```bash
export VOXPIPE_RETRIEVAL_BENCHMARK_ADMIN_DSN='postgresql://postgres:...@localhost:5432/voxpipe_benchmark'
export VOXPIPE_RETRIEVAL_BENCHMARK_APP_DSN='postgresql://voxpipe_app:...@localhost:5432/voxpipe_benchmark'
make benchmark-retrieval
```

To produce two comparable outputs:

```bash
mkdir -p artifacts/retrieval-benchmark
PYTHONPATH=src python scripts/benchmark_retrieval.py --confirm-disposable \
  --output artifacts/retrieval-benchmark/run-1.json
PYTHONPATH=src python scripts/benchmark_retrieval.py --confirm-disposable \
  --output artifacts/retrieval-benchmark/run-2.json
PYTHONPATH=src python scripts/compare_retrieval_benchmarks.py \
  artifacts/retrieval-benchmark/run-1.json \
  artifacts/retrieval-benchmark/run-2.json \
  --output artifacts/retrieval-benchmark/comparison.json
```

The versioned input manifest is
[`benchmarks/retrieval/manifest.json`](../../benchmarks/retrieval/manifest.json);
its JSON Schema and the aggregate result JSON Schema are stored alongside it.
The comparison validates both result schemas and requires identical stable
signatures. Timing and RSS values are intentionally excluded from that signature:
they are expected to vary between repeated runs.

## Metric interpretation

- `search_p50_ms`, `search_p95_ms` and `search_p99_ms` are end-to-end sequential
  service-call latencies for the fixed query set, including lexical and vector
  database queries and the entity-filter predicate.
- `search_throughput_qps` is measured query count divided by sequential workload
  wall time. It is not concurrent throughput.
- `index_build_ms` and `index_rebuild_ms` include generation creation, vector
  writes, validation and activation across all fixture transcripts.
- `process_max_rss_bytes` is the benchmark process high-water RSS; it excludes
  PostgreSQL server/container memory.
- `ranking_conformance` verifies that each synthetic query returns its declared
  expected segment at rank one and carries the currently active generation ID.
  This is a deterministic contract check, not a relevance-quality score. The per-query hash is computed from the sorted returned synthetic labels so database tie-ordering does not destabilize repeat runs; the expected top-1 match is still checked independently.

## Quality and evidence boundary

The fixture is synthetic and has no silver or human-judged relevance labels.
Accordingly, Recall@K, MRR and nDCG are explicitly marked
`quality_metrics.status=not_reported`; no human assessor or private relevance
dataset is required. The separate retrieval-silver evaluation path is not reused
as evidence for production hybrid retrieval because it evaluates a different
lexical baseline and corpus.

Do not describe these results as real-world relevance, production capacity,
multi-tenant fairness, target-host capacity or an application SLO. They apply
only to the recorded PostgreSQL/pgvector configuration, host and synthetic
single-client workload. For concurrent capacity and fairness, use the separate
controlled-host workstream and its own evidence gates.

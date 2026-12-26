# Streaming runtime benchmark

Run the repository-owned bounded ingress benchmark from the repository root:

```bash
PYTHONPATH=src python scripts/benchmark_streaming.py \
  --sessions 4 \
  --chunks-per-session 250 \
  --queue-chunks 8 \
  --queue-bytes 4194304 \
  --queue-duration-ms 8000 \
  --payload-bytes 3200 \
  --chunk-duration-ms 20 \
  --consumer-delay-ms 1
```

The JSON result records the workload profile, runtime environment, accepted and processed chunk counts, retryable backpressure count, throughput, queue-wait p50/p95/p99, processing p50/p95/p99, end-to-end p50/p95/p99, and per-session buffer high-water marks.

The benchmark uses fixed-size synthetic payloads and one producer/consumer pair per session. It exercises the real `StreamingRuntime`, `BoundedChunkBuffer`, reservation/lease accounting, chunk digest validation and retry behavior. It does not invoke a speech provider, a network transport or PostgreSQL. It is a deterministic CI rehearsal of the bounded runtime contract, not production capacity evidence.

For durable cursor and replay checks, CI runs `tests/test_streaming_postgres.py` against the disposable PostgreSQL service. The test verifies tenant RLS, idempotent chunk metadata, concurrent-session limits, durable event replay after constructing a new runtime instance, and the explicit `STREAM_RUNTIME_RESTARTED` terminal event. Raw audio bytes are never persisted by the journal.

Before making capacity claims, repeat the benchmark on a controlled host with representative payloads and record CPU/RAM, storage, network topology, provider configuration, concurrency, queue limits and failure/recovery behavior. A CI rehearsal does not authorize or substitute for a dedicated-host benchmark.

#!/usr/bin/env python3
"""Measure bounded VoxPipe streaming ingress with synthetic payloads and a slow consumer.

This benchmark measures the repository-owned buffer/lease path only. It does
not measure a speech provider, network transport, production SLO or host capacity.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import threading
import time
from collections import Counter
from uuid import uuid4

from voxpipe.streaming import (
    ChunkEnvelope,
    StreamingBackpressureError,
    StreamingLimits,
    StreamingRuntime,
    StreamingSessionRegistry,
)


def percentile(values: list[float], percentile_value: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, int(percentile_value * len(ordered) + 0.999999999))
    return round(ordered[min(rank, len(ordered)) - 1], 3)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, default=4)
    parser.add_argument("--chunks-per-session", type=int, default=100)
    parser.add_argument("--queue-chunks", type=int, default=8)
    parser.add_argument("--queue-bytes", type=int, default=4 * 1024 * 1024)
    parser.add_argument("--queue-duration-ms", type=int, default=8_000)
    parser.add_argument("--payload-bytes", type=int, default=3_200)
    parser.add_argument("--chunk-duration-ms", type=int, default=20)
    parser.add_argument("--consumer-delay-ms", type=float, default=0.5)
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    return parser


def validate_args(args: argparse.Namespace) -> None:
    bounds = (
        ("sessions", args.sessions, 1, 100),
        ("chunks-per-session", args.chunks_per_session, 1, 36_000),
        ("queue-chunks", args.queue_chunks, 1, 256),
        ("queue-bytes", args.queue_bytes, 1, 64 * 1024 * 1024),
        ("queue-duration-ms", args.queue_duration_ms, 1, 60_000),
        ("payload-bytes", args.payload_bytes, 1, 1_048_576),
        ("chunk-duration-ms", args.chunk_duration_ms, 1, 1_000),
        ("consumer-delay-ms", args.consumer_delay_ms, 0, 10_000),
        ("timeout-seconds", args.timeout_seconds, 1, 3_600),
    )
    for name, value, minimum, maximum in bounds:
        if isinstance(value, bool) or not minimum <= value <= maximum:
            raise ValueError(f"--{name} must be between {minimum} and {maximum}")
    if args.queue_bytes < args.payload_bytes:
        raise ValueError("--queue-bytes must fit at least one payload")
    if args.queue_duration_ms < args.chunk_duration_ms:
        raise ValueError("--queue-duration-ms must fit at least one chunk")


def run_benchmark(args: argparse.Namespace) -> dict:
    validate_args(args)
    tenant_id = str(uuid4())
    limits = StreamingLimits(
        max_concurrent_sessions=args.sessions,
        max_chunks_per_session=args.chunks_per_session,
    )
    registry = StreamingSessionRegistry(
        max_concurrent_sessions_per_tenant=args.sessions,
        max_retained_sessions_per_tenant=args.sessions,
        default_limits=limits,
    )
    runtime = StreamingRuntime(
        registry=registry,
        max_pending_chunks=args.queue_chunks,
        max_pending_bytes=args.queue_bytes,
        max_pending_duration_ms=args.queue_duration_ms,
    )
    base_now_ms = 1_000_000
    sessions = [
        runtime.create_session(tenant_id, now_ms=base_now_ms, limits=limits)
        for _ in range(args.sessions)
    ]
    payload = b"v" * args.payload_bytes
    digest = hashlib.sha256(payload).hexdigest()
    lock = threading.Lock()
    queue_wait_samples: list[float] = []
    processing_samples: list[float] = []
    end_to_end_samples: list[float] = []
    high_water_chunks = 0
    high_water_bytes = 0
    high_water_duration_ms = 0
    backpressure_count = 0
    processed = 0
    submitted = 0
    errors: Counter[str] = Counter()
    producers_done = [threading.Event() for _ in sessions]
    started = time.perf_counter()

    def producer(index: int) -> None:
        nonlocal backpressure_count, submitted
        session = sessions[index]
        try:
            for sequence in range(args.chunks_per_session):
                chunk = ChunkEnvelope(
                    session_id=session.session_id,
                    chunk_id=str(uuid4()),
                    sequence=sequence,
                    start_ms=sequence * args.chunk_duration_ms,
                    duration_ms=args.chunk_duration_ms,
                    byte_length=len(payload),
                    payload_sha256=digest,
                )
                deadline = time.perf_counter() + args.timeout_seconds
                while True:
                    try:
                        runtime.submit_chunk(
                            tenant_id, chunk, payload, now_ms=base_now_ms + 1,
                        )
                        with lock:
                            submitted += 1
                        break
                    except StreamingBackpressureError:
                        with lock:
                            backpressure_count += 1
                        if time.perf_counter() >= deadline:
                            with lock:
                                errors["producer_backpressure_timeout"] += 1
                            return
                        time.sleep(0.001)
        except Exception as exc:
            with lock:
                errors[type(exc).__name__] += 1
        finally:
            producers_done[index].set()

    def consumer(index: int) -> None:
        nonlocal processed, high_water_chunks, high_water_bytes, high_water_duration_ms
        session = sessions[index]
        try:
            while not producers_done[index].is_set() or runtime.buffer_snapshot(
                tenant_id, session.session_id,
            )["buffered_chunks"] > 0:
                lease = runtime.take_chunk(tenant_id, session.session_id, timeout=0.05)
                if lease is None:
                    continue
                process_started = time.perf_counter()
                if args.consumer_delay_ms:
                    time.sleep(args.consumer_delay_ms / 1000)
                processing_ms = (time.perf_counter() - process_started) * 1000
                end_to_end_ms = lease.queue_wait_ms + processing_ms
                snapshot = runtime.buffer_snapshot(tenant_id, session.session_id)
                with lock:
                    queue_wait_samples.append(lease.queue_wait_ms)
                    processing_samples.append(processing_ms)
                    end_to_end_samples.append(end_to_end_ms)
                    processed += 1
                    high_water_chunks = max(high_water_chunks, snapshot["high_water"]["chunks"])
                    high_water_bytes = max(high_water_bytes, snapshot["high_water"]["bytes"])
                    high_water_duration_ms = max(
                        high_water_duration_ms, snapshot["high_water"]["duration_ms"],
                    )
                lease.ack()
        except Exception as exc:
            with lock:
                errors[type(exc).__name__] += 1

    threads: list[threading.Thread] = []
    for index in range(args.sessions):
        threads.append(threading.Thread(target=producer, args=(index,), daemon=True))
        threads.append(threading.Thread(target=consumer, args=(index,), daemon=True))
    for thread in threads:
        thread.start()
    deadline = started + args.timeout_seconds
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.perf_counter()))
    alive = sum(thread.is_alive() for thread in threads)
    if alive:
        errors["worker_join_timeout"] += alive
    elapsed = max(time.perf_counter() - started, 0.000001)
    expected = args.sessions * args.chunks_per_session
    return {
        "benchmark": "voxpipe-streaming-bounded-ingress-v1",
        "workload_profile": "synthetic fixed-size audio payloads; one producer and one slow consumer per session; no provider or network",
        "workload": {
            "sessions": args.sessions,
            "chunks_per_session": args.chunks_per_session,
            "expected_chunks": expected,
            "payload_bytes": args.payload_bytes,
            "chunk_duration_ms": args.chunk_duration_ms,
            "queue_chunks": args.queue_chunks,
            "queue_bytes": args.queue_bytes,
            "queue_duration_ms": args.queue_duration_ms,
            "consumer_delay_ms": args.consumer_delay_ms,
        },
        "elapsed_seconds": round(elapsed, 6),
        "submitted_chunks": submitted,
        "processed_chunks": processed,
        "backpressure_count": backpressure_count,
        "throughput_chunks_per_second": round(processed / elapsed, 3),
        "queue_wait_ms": {
            "p50": percentile(queue_wait_samples, 0.50),
            "p95": percentile(queue_wait_samples, 0.95),
            "p99": percentile(queue_wait_samples, 0.99),
        },
        "processing_ms": {
            "p50": percentile(processing_samples, 0.50),
            "p95": percentile(processing_samples, 0.95),
            "p99": percentile(processing_samples, 0.99),
        },
        "end_to_end_ms": {
            "p50": percentile(end_to_end_samples, 0.50),
            "p95": percentile(end_to_end_samples, 0.95),
            "p99": percentile(end_to_end_samples, 0.99),
        },
        "buffer_high_water": {
            "chunks": high_water_chunks,
            "bytes": high_water_bytes,
            "duration_ms": high_water_duration_ms,
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "errors": dict(errors),
        "complete": submitted == expected and processed == expected and not errors and alive == 0,
        "limitations": [
            "Measures only the repository-owned bounded queue/lease path with synthetic bytes.",
            "Does not measure provider inference, network transport, PostgreSQL latency or end-to-end speech quality.",
            "A CI rehearsal is technical evidence only and does not authorize or substitute for a controlled-host capacity benchmark.",
            "Repeat with representative payloads and record host CPU/RAM, storage, network and provider configuration before making capacity claims.",
        ],
    }


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = run_benchmark(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

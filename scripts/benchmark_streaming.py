#!/usr/bin/env python3
"""Measure bounded streaming ingress/egress with synthetic payloads and slow consumers.

This benchmark measures the repository-owned queue/lease path only. It does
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
    parser.add_argument("--egress-events", type=int, default=256)
    parser.add_argument("--egress-bytes", type=int, default=4 * 1024 * 1024)
    parser.add_argument("--payload-bytes", type=int, default=3_200)
    parser.add_argument("--chunk-duration-ms", type=int, default=20)
    parser.add_argument("--consumer-delay-ms", type=float, default=0.5)
    parser.add_argument("--timeout-seconds", type=float, default=120.0)
    return parser


def validate_args(args: argparse.Namespace) -> None:
    bounds = (
        ("sessions", args.sessions, 1, 32),
        ("chunks-per-session", args.chunks_per_session, 1, 4_999),
        ("queue-chunks", args.queue_chunks, 1, 256),
        ("queue-bytes", args.queue_bytes, 1, 64 * 1024 * 1024),
        ("queue-duration-ms", args.queue_duration_ms, 1, 60_000),
        ("egress-events", args.egress_events, 1, 1_024),
        ("egress-bytes", args.egress_bytes, 1, 16 * 1024 * 1024),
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
        max_events_per_session=args.chunks_per_session * 2 + 1,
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
        max_egress_events=args.egress_events,
        max_egress_bytes=args.egress_bytes,
    )
    base_now_ms = 1_000_000
    sessions = [
        runtime.create_session(tenant_id, now_ms=base_now_ms, limits=limits)
        for _ in range(args.sessions)
    ]
    payload = b"v" * args.payload_bytes
    digest = hashlib.sha256(payload).hexdigest()
    lock = threading.Lock()
    ingress_queue_wait_samples: list[float] = []
    processing_samples: list[float] = []
    egress_queue_wait_samples: list[float] = []
    end_to_end_samples: list[float] = []
    processing_by_chunk: dict[tuple[str, int], float] = {}
    ingress_high_water = {"chunks": 0, "bytes": 0, "duration_ms": 0}
    egress_high_water = {"events": 0, "bytes": 0}
    ingress_backpressure_count = 0
    egress_backpressure_count = 0
    processed_chunks = 0
    submitted_chunks = 0
    processed_events = 0
    errors: Counter[str] = Counter()
    producers_done = [threading.Event() for _ in sessions]
    chunks_processed = [0 for _ in sessions]
    started = time.perf_counter()

    def producer(index: int) -> None:
        nonlocal ingress_backpressure_count, submitted_chunks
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
                            submitted_chunks += 1
                        break
                    except StreamingBackpressureError as exc:
                        if exc.direction != "ingress":
                            raise
                        with lock:
                            ingress_backpressure_count += 1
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

    def ingress_consumer(index: int) -> None:
        nonlocal processed_chunks, egress_backpressure_count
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
                ingress_wait_ms = lease.queue_wait_ms
                key = (session.session_id, lease.envelope.sequence)
                with lock:
                    ingress_queue_wait_samples.append(ingress_wait_ms)
                    processing_samples.append(processing_ms)
                    processing_by_chunk[key] = ingress_wait_ms + processing_ms
                    snapshot = runtime.buffer_snapshot(tenant_id, session.session_id)
                    ingress_high_water["chunks"] = max(
                        ingress_high_water["chunks"], snapshot["high_water"]["chunks"],
                    )
                    ingress_high_water["bytes"] = max(
                        ingress_high_water["bytes"], snapshot["high_water"]["bytes"],
                    )
                    ingress_high_water["duration_ms"] = max(
                        ingress_high_water["duration_ms"], snapshot["high_water"]["duration_ms"],
                    )
                try:
                    runtime.emit_partial(
                        tenant_id, session.session_id,
                        text=f"partial-{lease.envelope.sequence}",
                        source_sequence=lease.envelope.sequence,
                        now_ms=base_now_ms + 2,
                    )
                    runtime.emit_final(
                        tenant_id, session.session_id,
                        segment_id=str(uuid4()),
                        text=f"final-{lease.envelope.sequence}",
                        start_ms=lease.envelope.start_ms,
                        end_ms=lease.envelope.start_ms + lease.envelope.duration_ms,
                        source_sequence=lease.envelope.sequence,
                        now_ms=base_now_ms + 3,
                    )
                except StreamingBackpressureError:
                    with lock:
                        egress_backpressure_count += 1
                    raise
                finally:
                    lease.ack()
                with lock:
                    processed_chunks += 1
                    chunks_processed[index] += 1
        except Exception as exc:
            with lock:
                errors[type(exc).__name__] += 1

    def egress_consumer(index: int) -> None:
        nonlocal processed_events
        session = sessions[index]
        try:
            while (
                not producers_done[index].is_set()
                or chunks_processed[index] < args.chunks_per_session
                or runtime.event_buffer_snapshot(tenant_id, session.session_id)["buffered_events"] > 0
            ):
                lease = runtime.take_event(tenant_id, session.session_id, timeout=0.05)
                if lease is None:
                    continue
                event = lease.event
                with lock:
                    egress_queue_wait_samples.append(lease.queue_wait_ms)
                    processed_events += 1
                    if event.event_type == "transcript.final":
                        key = (session.session_id, event.payload["source_chunk_sequence"])
                        base_latency = processing_by_chunk.pop(key, 0.0)
                        end_to_end_samples.append(base_latency + lease.queue_wait_ms)
                    snapshot = runtime.event_buffer_snapshot(tenant_id, session.session_id)
                    egress_high_water["events"] = max(
                        egress_high_water["events"], snapshot["high_water"]["events"],
                    )
                    egress_high_water["bytes"] = max(
                        egress_high_water["bytes"], snapshot["high_water"]["bytes"],
                    )
                lease.ack()
        except Exception as exc:
            with lock:
                errors[type(exc).__name__] += 1

    threads: list[threading.Thread] = []
    for index in range(args.sessions):
        threads.append(threading.Thread(target=producer, args=(index,), daemon=True))
        threads.append(threading.Thread(target=ingress_consumer, args=(index,), daemon=True))
        threads.append(threading.Thread(target=egress_consumer, args=(index,), daemon=True))
    for thread in threads:
        thread.start()
    deadline = started + args.timeout_seconds
    for thread in threads:
        thread.join(timeout=max(0.0, deadline - time.perf_counter()))
    alive = sum(thread.is_alive() for thread in threads)
    if alive:
        errors["worker_join_timeout"] += alive
    elapsed = max(time.perf_counter() - started, 0.000001)
    expected_chunks = args.sessions * args.chunks_per_session
    expected_events = expected_chunks * 2
    runtime.close()
    return {
        "benchmark": "voxpipe-streaming-bounded-ingress-egress-v1",
        "workload_profile": "synthetic fixed-size audio payloads; one producer, one processing consumer and one event consumer per session; no provider or network",
        "workload": {
            "sessions": args.sessions,
            "chunks_per_session": args.chunks_per_session,
            "expected_chunks": expected_chunks,
            "expected_events": expected_events,
            "payload_bytes": args.payload_bytes,
            "chunk_duration_ms": args.chunk_duration_ms,
            "ingress_queue_chunks": args.queue_chunks,
            "ingress_queue_bytes": args.queue_bytes,
            "ingress_queue_duration_ms": args.queue_duration_ms,
            "egress_queue_events": args.egress_events,
            "egress_queue_bytes": args.egress_bytes,
            "consumer_delay_ms": args.consumer_delay_ms,
        },
        "elapsed_seconds": round(elapsed, 6),
        "submitted_chunks": submitted_chunks,
        "processed_chunks": processed_chunks,
        "processed_events": processed_events,
        "ingress_backpressure_count": ingress_backpressure_count,
        "egress_backpressure_count": egress_backpressure_count,
        "throughput_chunks_per_second": round(processed_chunks / elapsed, 3),
        "throughput_events_per_second": round(processed_events / elapsed, 3),
        "ingress_queue_wait_ms": {
            "p50": percentile(ingress_queue_wait_samples, 0.50),
            "p95": percentile(ingress_queue_wait_samples, 0.95),
            "p99": percentile(ingress_queue_wait_samples, 0.99),
        },
        "processing_ms": {
            "p50": percentile(processing_samples, 0.50),
            "p95": percentile(processing_samples, 0.95),
            "p99": percentile(processing_samples, 0.99),
        },
        "egress_queue_wait_ms": {
            "p50": percentile(egress_queue_wait_samples, 0.50),
            "p95": percentile(egress_queue_wait_samples, 0.95),
            "p99": percentile(egress_queue_wait_samples, 0.99),
        },
        "end_to_end_ms": {
            "p50": percentile(end_to_end_samples, 0.50),
            "p95": percentile(end_to_end_samples, 0.95),
            "p99": percentile(end_to_end_samples, 0.99),
        },
        "buffer_high_water": {
            "ingress": ingress_high_water,
            "egress": egress_high_water,
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpu_count": os.cpu_count(),
        },
        "errors": dict(errors),
        "complete": (
            submitted_chunks == expected_chunks
            and processed_chunks == expected_chunks
            and processed_events == expected_events
            and not errors
            and alive == 0
        ),
        "limitations": [
            "Measures only the repository-owned bounded queue/lease path with synthetic bytes and synthetic transcript events.",
            "Does not measure provider inference, network transport, PostgreSQL latency or end-to-end speech quality.",
            "A CI rehearsal is technical evidence only and does not authorize or substitute for a controlled-host capacity benchmark.",
            "Repeat with representative payloads and record host CPU/RAM, storage, network, provider configuration, concurrency and failure/recovery behavior before making capacity claims.",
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

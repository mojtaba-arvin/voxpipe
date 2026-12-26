"""Unit and synthetic integration tests for bounded streaming runtime behavior."""
from __future__ import annotations

import hashlib
import unittest
from threading import Event
from uuid import uuid4

from scripts.benchmark_streaming import build_parser, run_benchmark
from voxpipe.streaming import (
    ChunkEnvelope,
    StreamingBackpressureError,
    StreamingLimits,
    StreamingProtocolError,
    StreamingRuntime,
    StreamingSessionRegistry,
)


class FakeResource:
    def __init__(self) -> None:
        self.closed = False
        self.closed_event = Event()

    def close(self) -> None:
        self.closed = True
        self.closed_event.set()


class FakeProcessor:
    def process_chunk(self, session, chunk, payload, *, now_ms):
        partial = session.partial_hypothesis(
            text="partial", source_sequence=chunk.sequence, now_ms=now_ms,
        )
        final = session.final_segment(
            segment_id=str(uuid4()),
            text="final",
            start_ms=chunk.start_ms,
            end_ms=chunk.start_ms + chunk.duration_ms,
            source_sequence=chunk.sequence,
            now_ms=now_ms,
        )
        return partial, final


class FailingProcessor:
    def process_chunk(self, session, chunk, payload, *, now_ms):
        raise RuntimeError("provider detail must not escape")



class BlockingProcessor:
    def __init__(self, resource: FakeResource) -> None:
        self.resource = resource

    def process_chunk(self, session, chunk, payload, *, now_ms):
        self.resource.closed_event.wait(timeout=5)
        return ()


class StreamingRuntimeTests(unittest.TestCase):
    def tearDown(self) -> None:
        self.runtime.close()

    def setUp(self) -> None:
        self.tenant_id = str(uuid4())
        self.now_ms = 10_000
        self.limits = StreamingLimits(
            max_chunk_bytes=4,
            max_chunk_duration_ms=1_000,
            max_session_duration_ms=10_000,
            max_concurrent_sessions=1,
            max_chunks_per_session=10,
            max_events_per_session=10,
        )
        registry = StreamingSessionRegistry(
            max_concurrent_sessions_per_tenant=1,
            max_retained_sessions_per_tenant=4,
            default_limits=self.limits,
        )
        self.runtime = StreamingRuntime(
            registry=registry,
            max_pending_chunks=1,
            max_pending_bytes=4,
            max_pending_duration_ms=1_000,
        )
        self.session = self.runtime.create_session(
            self.tenant_id, now_ms=self.now_ms, limits=self.limits,
        )

    def chunk(self, sequence: int, payload: bytes = b"data") -> ChunkEnvelope:
        return ChunkEnvelope(
            session_id=self.session.session_id,
            chunk_id=str(uuid4()),
            sequence=sequence,
            start_ms=sequence * 1_000,
            duration_ms=1_000,
            byte_length=len(payload),
            payload_sha256=hashlib.sha256(payload).hexdigest(),
        )

    def test_backpressure_does_not_advance_protocol_cursor(self) -> None:
        first = self.chunk(0)
        second = self.chunk(1)
        self.assertEqual(self.runtime.submit_chunk(
            self.tenant_id, first, b"data", now_ms=self.now_ms + 1,
        ), "accepted")
        with self.assertRaises(StreamingBackpressureError) as raised:
            self.runtime.submit_chunk(
                self.tenant_id, second, b"data", now_ms=self.now_ms + 1,
            )
        self.assertEqual(raised.exception.code, "STREAM_BACKPRESSURE")
        self.assertGreaterEqual(raised.exception.retry_after_ms, 1)
        self.assertEqual(self.session.next_sequence, 1)
        lease = self.runtime.take_chunk(self.tenant_id, self.session.session_id, timeout=0.1)
        self.assertIsNotNone(lease)
        self.assertEqual(lease.envelope.sequence, 0)
        lease.ack()
        self.assertEqual(self.runtime.submit_chunk(
            self.tenant_id, second, b"data", now_ms=self.now_ms + 1,
        ), "accepted")
        self.assertEqual(self.session.next_sequence, 2)

    def test_duplicate_chunk_is_idempotent_and_not_requeued(self) -> None:
        chunk = self.chunk(0)
        self.assertEqual(self.runtime.submit_chunk(
            self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1,
        ), "accepted")
        self.assertEqual(self.runtime.submit_chunk(
            self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1,
        ), "duplicate")
        snapshot = self.runtime.buffer_snapshot(self.tenant_id, self.session.session_id)
        self.assertEqual(snapshot["buffered_chunks"], 1)
        self.assertEqual(snapshot["queued_chunks"], 1)

    def test_payload_digest_is_checked_before_cursor_advance(self) -> None:
        chunk = self.chunk(0)
        with self.assertRaises(StreamingProtocolError):
            self.runtime.submit_chunk(
                self.tenant_id, chunk, b"evil", now_ms=self.now_ms + 1,
            )
        self.assertEqual(self.session.next_sequence, 0)
        self.assertEqual(
            self.runtime.buffer_snapshot(self.tenant_id, self.session.session_id)["buffered_chunks"],
            0,
        )

    def test_lease_retry_preserves_fifo_order_and_capacity(self) -> None:
        chunk = self.chunk(0)
        self.runtime.submit_chunk(self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1)
        lease = self.runtime.take_chunk(self.tenant_id, self.session.session_id, timeout=0.1)
        self.assertTrue(lease.retry())
        retried = self.runtime.take_chunk(self.tenant_id, self.session.session_id, timeout=0.1)
        self.assertEqual(retried.envelope.sequence, 0)
        self.assertTrue(retried.ack())
        self.assertFalse(retried.ack())
        self.assertEqual(
            self.runtime.buffer_snapshot(self.tenant_id, self.session.session_id)["buffered_chunks"],
            0,
        )

    def test_cancel_closes_ingress_and_provider_resources(self) -> None:
        resource = FakeResource()
        self.runtime.register_provider_resource(
            self.tenant_id, self.session.session_id, resource, now_ms=self.now_ms + 1,
        )
        event = self.runtime.cancel_session(
            self.tenant_id, self.session.session_id, now_ms=self.now_ms + 1,
        )
        self.assertEqual(event.event_type, "session.cancelled")
        self.assertTrue(resource.closed)
        self.assertTrue(
            self.runtime.buffer_snapshot(self.tenant_id, self.session.session_id)["closed"]
        )
        self.assertTrue(
            self.runtime.event_buffer_snapshot(self.tenant_id, self.session.session_id)["closed"]
        )
        with self.assertRaises(StreamingProtocolError):
            self.runtime.submit_chunk(
                self.tenant_id, self.chunk(0), b"data", now_ms=self.now_ms + 2,
            )


    def test_slow_egress_consumer_gets_backpressure_without_losing_event(self) -> None:
        registry = StreamingSessionRegistry(
            max_concurrent_sessions_per_tenant=1,
            max_retained_sessions_per_tenant=2,
            default_limits=self.limits,
        )
        runtime = StreamingRuntime(
            registry=registry,
            max_pending_chunks=1,
            max_pending_bytes=4,
            max_pending_duration_ms=1_000,
            max_egress_events=1,
            max_egress_bytes=4_096,
        )
        try:
            session = runtime.create_session(
                self.tenant_id, now_ms=self.now_ms, limits=self.limits,
            )
            chunk = ChunkEnvelope(
                session_id=session.session_id,
                chunk_id=str(uuid4()),
                sequence=0,
                start_ms=0,
                duration_ms=1_000,
                byte_length=4,
                payload_sha256=hashlib.sha256(b"data").hexdigest(),
            )
            runtime.submit_chunk(self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1)
            runtime.emit_partial(
                self.tenant_id, session.session_id, text="partial",
                source_sequence=0, now_ms=self.now_ms + 2,
            )
            with self.assertRaises(StreamingBackpressureError) as raised:
                runtime.emit_final(
                    self.tenant_id, session.session_id, segment_id=str(uuid4()),
                    text="final", start_ms=0, end_ms=1_000,
                    source_sequence=0, now_ms=self.now_ms + 3,
                )
            self.assertEqual(raised.exception.direction, "egress")
            self.assertEqual(session.event_sequence, 2)
            self.assertEqual(
                runtime.event_buffer_snapshot(self.tenant_id, session.session_id)["buffered_events"],
                1,
            )
            lease = runtime.take_event(self.tenant_id, session.session_id, timeout=0.1)
            self.assertEqual(lease.event.event_type, "transcript.partial")
            lease.ack()
            replay, cursor = runtime.reconnect(
                self.tenant_id, session.session_id, 1, now_ms=self.now_ms + 4,
            )
            self.assertEqual([event.event_type for event in replay], ["transcript.final"])
            self.assertEqual(cursor.last_event_sequence, 2)
        finally:
            runtime.close()

    def test_provider_timeout_cancels_provider_resource(self) -> None:
        resource = FakeResource()
        processor = BlockingProcessor(resource)
        self.runtime.register_provider_resource(
            self.tenant_id, self.session.session_id, resource, now_ms=self.now_ms + 1,
        )
        chunk = self.chunk(0)
        self.runtime.submit_chunk(self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1)
        with self.assertRaises(StreamingProtocolError):
            self.runtime.process_next(
                self.tenant_id, self.session.session_id, processor,
                now_ms=self.now_ms + 2, timeout=0.1, provider_timeout_seconds=0.01,
            )
        self.assertTrue(resource.closed)
        self.assertEqual(self.session.state.value, "failed")
        event = self.session.events_after(self.session.event_sequence - 1)[0]
        self.assertEqual(event.payload["error_code"], "STREAM_PROVIDER_TIMEOUT")

    def test_provider_failure_is_terminal_and_releases_resources(self) -> None:
        resource = FakeResource()
        self.runtime.register_provider_resource(
            self.tenant_id, self.session.session_id, resource, now_ms=self.now_ms + 1,
        )
        chunk = self.chunk(0)
        self.runtime.submit_chunk(self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1)
        with self.assertRaises(StreamingProtocolError):
            self.runtime.process_next(
                self.tenant_id, self.session.session_id, FailingProcessor(),
                now_ms=self.now_ms + 2, timeout=0.1,
            )
        self.assertEqual(self.session.state.value, "failed")
        self.assertTrue(resource.closed)
        event = self.session.events_after(self.session.event_sequence - 1)[0]
        self.assertEqual(event.event_type, "session.failed")
        self.assertEqual(event.payload["error_code"], "STREAM_PROCESSING_FAILED")

    def test_processor_emits_partial_and_immutable_final_events(self) -> None:
        chunk = self.chunk(0)
        self.runtime.submit_chunk(self.tenant_id, chunk, b"data", now_ms=self.now_ms + 1)
        events = self.runtime.process_next(
            self.tenant_id, self.session.session_id, FakeProcessor(),
            now_ms=self.now_ms + 2, timeout=0.1,
        )
        self.assertEqual([event.event_type for event in events], [
            "transcript.partial", "transcript.final",
        ])
        self.assertFalse(events[0].payload["immutable"])
        self.assertTrue(events[1].payload["immutable"])
        self.assertEqual(events[1].payload["transcript_revision"], 1)

    def test_synthetic_benchmark_reports_latency_and_hard_buffer_bounds(self) -> None:
        args = build_parser().parse_args([
            "--sessions", "2",
            "--chunks-per-session", "12",
            "--queue-chunks", "1",
            "--queue-bytes", "4096",
            "--queue-duration-ms", "1000",
            "--payload-bytes", "32",
            "--chunk-duration-ms", "20",
            "--consumer-delay-ms", "1",
            "--timeout-seconds", "10",
        ])
        result = run_benchmark(args)
        self.assertTrue(result["complete"], result)
        self.assertEqual(result["processed_chunks"], 24)
        self.assertGreater(result["throughput_chunks_per_second"], 0)
        for key in ("p50", "p95", "p99"):
            self.assertIsNotNone(result["ingress_queue_wait_ms"][key])
            self.assertIsNotNone(result["egress_queue_wait_ms"][key])
            self.assertIsNotNone(result["processing_ms"][key])
            self.assertIsNotNone(result["end_to_end_ms"][key])
        self.assertEqual(result["processed_events"], 48)
        self.assertLessEqual(result["buffer_high_water"]["ingress"]["chunks"], 1)
        self.assertLessEqual(result["buffer_high_water"]["ingress"]["bytes"], 4096)
        self.assertLessEqual(result["buffer_high_water"]["ingress"]["duration_ms"], 1000)
        self.assertLessEqual(result["buffer_high_water"]["egress"]["events"], 256)
        self.assertLessEqual(result["buffer_high_water"]["egress"]["bytes"], 4 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()

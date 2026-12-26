"""Streaming protocol state, sequencing, resource ownership, and recovery tests."""
from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from voxpipe.streaming.protocol import (
    ChunkEnvelope,
    SessionState,
    StreamingLimits,
    StreamingProtocolError,
    StreamingResourceReleaseError,
    StreamingSession,
    StreamingSessionLimitExceeded,
    StreamingSessionNotFound,
    StreamingSessionRegistry,
    negotiate_protocol_version,
)

SESSION = "00000000-0000-4000-8000-000000000001"
CHUNK_A = "00000000-0000-4000-8000-000000000002"
CHUNK_B = "00000000-0000-4000-8000-000000000003"
SEGMENT = "00000000-0000-4000-8000-000000000004"
SEGMENT_CORRECTION = "00000000-0000-4000-8000-000000000005"
TENANT_A = "00000000-0000-4000-8000-000000000010"
TENANT_B = "00000000-0000-4000-8000-000000000011"


def chunk(sequence=0, start=0, digest="a"):
    return ChunkEnvelope(
        session_id=SESSION, chunk_id=CHUNK_A if sequence == 0 else CHUNK_B,
        sequence=sequence, start_ms=start, duration_ms=100, byte_length=3200,
        payload_sha256=digest * 64,
    )


def session():
    return StreamingSession(SESSION, 1000, 10000)


class FakeResource:
    def __init__(self, *, failures=0):
        self.failures = failures
        self.close_calls = 0

    def close(self):
        self.close_calls += 1
        if self.failures:
            self.failures -= 1
            raise OSError("synthetic close failure")


class StreamingProtocolTests(unittest.TestCase):
    def test_accepts_ordered_chunks_and_idempotent_duplicate(self):
        value = session()
        self.assertEqual(value.accept_chunk(chunk(), now_ms=1001), "accepted")
        self.assertEqual(value.accept_chunk(chunk(), now_ms=1002), "duplicate")
        self.assertEqual(value.accept_chunk(chunk(1, 100, "b"), now_ms=1003), "accepted")
        self.assertEqual(value.next_sequence, 2)

    def test_rejects_out_of_order_conflicting_duplicate_and_wrong_session(self):
        value = session()
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(1, 100, "b"), now_ms=1001)
        value.accept_chunk(chunk(), now_ms=1001)
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(0, 0, "c"), now_ms=1002)
        foreign = ChunkEnvelope(
            session_id="00000000-0000-4000-8000-000000000099", chunk_id=CHUNK_B,
            sequence=1, start_ms=100, duration_ms=100, byte_length=3200, payload_sha256="b" * 64,
        )
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(foreign, now_ms=1002)

    def test_chunk_id_cannot_be_reused_for_another_sequence(self):
        value = session()
        value.accept_chunk(chunk(), now_ms=1001)
        reused = ChunkEnvelope(
            session_id=SESSION, chunk_id=CHUNK_A, sequence=1, start_ms=100,
            duration_ms=100, byte_length=3200, payload_sha256="b" * 64,
        )
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(reused, now_ms=1002)

    def test_partial_final_and_resume_cursors_preserve_event_order(self):
        value = session()
        value.accept_chunk(chunk(), now_ms=1001)
        partial = value.partial_hypothesis(text="hello", source_sequence=0, now_ms=1002)
        final = value.final_segment(
            segment_id=SEGMENT, text="hello", start_ms=0, end_ms=100,
            source_sequence=0, now_ms=1003,
        )
        self.assertFalse(partial.payload["immutable"])
        self.assertTrue(final.payload["immutable"])
        self.assertEqual(final.payload["transcript_revision"], 1)
        self.assertEqual(final.event_sequence, partial.event_sequence + 1)
        self.assertEqual(value.events_after(1), (final,))
        self.assertEqual(
            value.resume_cursor.next_chunk_sequence, 1,
        )
        self.assertEqual(value.resume_cursor.last_event_sequence, 2)
        self.assertEqual(value.resume_cursor.transcript_revision, 1)
        self.assertEqual(value.events_after(value.resume_cursor), ())

    def test_final_segments_are_bounded_to_source_chunk_and_corrections_are_new_revisions(self):
        value = session()
        value.accept_chunk(chunk(), now_ms=1001)
        with self.assertRaises(StreamingProtocolError):
            value.final_segment(
                segment_id=SEGMENT, text="outside", start_ms=0, end_ms=101,
                source_sequence=0, now_ms=1002,
            )
        first = value.final_segment(
            segment_id=SEGMENT, text="hello", start_ms=0, end_ms=100,
            source_sequence=0, now_ms=1003,
        )
        with self.assertRaises(StreamingProtocolError):
            value.final_segment(
                segment_id=SEGMENT, text="mutated", start_ms=0, end_ms=100,
                source_sequence=0, now_ms=1004,
            )
        correction = value.final_segment(
            segment_id=SEGMENT_CORRECTION, text="hello there", start_ms=0, end_ms=100,
            source_sequence=0, now_ms=1005,
        )
        self.assertEqual(first.payload["transcript_revision"], 1)
        self.assertEqual(correction.payload["transcript_revision"], 2)
        self.assertEqual(value.events_after(0), (first, correction))
        self.assertEqual(value.events_after(1), (correction,))

    def test_rejects_chunk_bounds_and_non_monotonic_timestamps(self):
        value = session()
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(ChunkEnvelope(
                SESSION, CHUNK_A, 0, 0, 1001, 3200, "a" * 64
            ), now_ms=1001)
        value.accept_chunk(chunk(), now_ms=1001)
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(1, 50, "b"), now_ms=1002)

    def test_cancel_emits_terminal_event_and_releases_provider_and_storage_resources(self):
        value = session()
        provider = FakeResource()
        storage = FakeResource()
        value.register_resource(provider, now_ms=1001)
        value.register_resource(storage, now_ms=1001)
        event = value.cancel(now_ms=1002)
        self.assertEqual(value.state, SessionState.CANCELLED)
        self.assertEqual(event.event_type, "session.cancelled")
        self.assertEqual(provider.close_calls, 1)
        self.assertEqual(storage.close_calls, 1)
        self.assertEqual(value.events_after(0), (event,))
        with self.assertRaises(TypeError):
            event.payload["mutated"] = True
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(), now_ms=1003)

    def test_expiry_emits_terminal_event_and_releases_resources(self):
        value = session()
        resource = FakeResource()
        value.register_resource(resource, now_ms=1001)
        event = value.expire(now_ms=10000)
        self.assertEqual(value.state, SessionState.EXPIRED)
        self.assertEqual(event.event_type, "session.expired")
        self.assertEqual(resource.close_calls, 1)
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(), now_ms=10001)

    def test_resource_release_attempts_all_handles_and_failed_close_can_be_retried(self):
        value = session()
        flaky = FakeResource(failures=1)
        reliable = FakeResource()
        value.register_resource(flaky, now_ms=1001)
        value.register_resource(reliable, now_ms=1001)
        with self.assertRaises(StreamingResourceReleaseError):
            value.cancel(now_ms=1002)
        self.assertEqual(value.state, SessionState.CANCELLED)
        self.assertEqual(flaky.close_calls, 1)
        self.assertEqual(reliable.close_calls, 1)
        value.release_resources()
        self.assertEqual(flaky.close_calls, 2)
        self.assertEqual(reliable.close_calls, 1)

    def test_failed_terminal_event_uses_safe_error_code(self):
        value = session()
        event = value.fail(error_code="PROVIDER_CANCELLED", now_ms=1001)
        self.assertEqual(value.state, SessionState.FAILED)
        self.assertEqual(event.event_type, "session.failed")
        self.assertEqual(event.payload, {"error_code": "PROVIDER_CANCELLED"})
        invalid = session()
        with self.assertRaises(StreamingProtocolError):
            invalid.fail(error_code="provider secret", now_ms=1001)
        self.assertEqual(invalid.state, SessionState.CREATED)

    def test_registry_enforces_tenant_isolation_concurrency_and_expiry(self):
        registry = StreamingSessionRegistry(max_concurrent_sessions_per_tenant=1)
        first = registry.create_session(TENANT_A, now_ms=1000)
        with self.assertRaises(StreamingSessionLimitExceeded):
            registry.create_session(TENANT_A, now_ms=1001)
        with self.assertRaises(StreamingSessionLimitExceeded):
            registry.create_session(TENANT_A.upper(), now_ms=1001)
        other = registry.create_session(TENANT_B, now_ms=1001)
        self.assertNotEqual(first.session_id, other.session_id)
        with self.assertRaises(StreamingSessionNotFound):
            registry.get_session(TENANT_B, first.session_id)
        foreign_resource = FakeResource()
        with self.assertRaises(StreamingSessionNotFound):
            registry.register_resource(TENANT_B, first.session_id, foreign_resource, now_ms=1002)
        self.assertEqual(foreign_resource.close_calls, 0)
        self.assertEqual(registry.active_session_count(TENANT_A, now_ms=1002), 1)
        expired_events = registry.expire_due(now_ms=other.expires_at_ms)
        self.assertEqual(len(expired_events), 2)
        replacement = registry.create_session(TENANT_A, now_ms=other.expires_at_ms + 1)
        self.assertEqual(replacement.state, SessionState.CREATED)

    def test_registry_retries_terminal_resource_cleanup_and_reports_effective_limit(self):
        registry = StreamingSessionRegistry(
            max_concurrent_sessions_per_tenant=2,
            default_limits=StreamingLimits(max_concurrent_sessions=4),
        )
        value = registry.create_session(TENANT_A, now_ms=1000)
        self.assertEqual(value.limits.max_concurrent_sessions, 2)
        flaky = FakeResource(failures=1)
        value.register_resource(flaky, now_ms=1001)
        with self.assertRaises(StreamingResourceReleaseError):
            registry.cancel_session(TENANT_A, value.session_id, now_ms=1002)
        registry.expire_due(now_ms=1003)
        self.assertEqual(flaky.close_calls, 2)

    def test_registry_prunes_only_terminal_sessions_to_bound_tenant_memory(self):
        registry = StreamingSessionRegistry(
            max_concurrent_sessions_per_tenant=1,
            max_retained_sessions_per_tenant=2,
        )
        first = registry.create_session(TENANT_A, now_ms=1000)
        registry.cancel_session(TENANT_A, first.session_id, now_ms=1001)
        second = registry.create_session(TENANT_A, now_ms=1002)
        registry.complete_session(TENANT_A, second.session_id, now_ms=1003)
        third = registry.create_session(TENANT_A, now_ms=1004)
        self.assertEqual(registry.active_session_count(TENANT_A, now_ms=1005), 1)
        with self.assertRaises(StreamingSessionNotFound):
            registry.get_session(TENANT_A, first.session_id)
        self.assertEqual(registry.get_session(TENANT_A, third.session_id), third)

    def test_registry_concurrent_create_is_atomic_per_tenant(self):
        registry = StreamingSessionRegistry(max_concurrent_sessions_per_tenant=2)
        barrier = Barrier(8)

        def create_one(_):
            barrier.wait()
            try:
                registry.create_session(TENANT_A, now_ms=1000)
            except StreamingSessionLimitExceeded:
                return False
            return True

        with ThreadPoolExecutor(max_workers=8) as executor:
            outcomes = list(executor.map(create_one, range(8)))
        self.assertEqual(sum(outcomes), 2)
        self.assertEqual(registry.active_session_count(TENANT_A, now_ms=1001), 2)

    def test_protocol_version_negotiation_fails_closed(self):
        self.assertEqual(negotiate_protocol_version(["0.9.0", "1.0.0"]), "1.0.0")
        with self.assertRaises(StreamingProtocolError):
            negotiate_protocol_version(["0.9.0"])
        with self.assertRaises(StreamingProtocolError):
            negotiate_protocol_version([])
        registry = StreamingSessionRegistry()
        with self.assertRaises(StreamingProtocolError):
            registry.create_session(TENANT_A, now_ms=1000, offered_protocol_versions=["0.9.0"])
        self.assertEqual(registry.active_session_count(TENANT_A, now_ms=1001), 0)

    def test_session_chunk_and_event_caps_reserve_terminal_lifecycle_event(self):
        value = StreamingSession(
            SESSION, 1000, 10000,
            limits=StreamingLimits(max_chunks_per_session=1, max_events_per_session=2),
        )
        value.accept_chunk(chunk(), now_ms=1001)
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(1, 100, "b"), now_ms=1002)
        partial = value.partial_hypothesis(text="hello", source_sequence=0, now_ms=1002)
        with self.assertRaises(StreamingProtocolError):
            value.partial_hypothesis(text="another update", source_sequence=0, now_ms=1003)
        terminal = value.cancel(now_ms=1004)
        self.assertEqual(partial.event_sequence, 1)
        self.assertEqual(terminal.event_sequence, 2)
        self.assertEqual(value.state, SessionState.CANCELLED)

    def test_limits_are_bounded(self):
        with self.assertRaises(StreamingProtocolError):
            StreamingLimits(max_chunk_bytes=2_000_000)
        with self.assertRaises(StreamingProtocolError):
            StreamingLimits(max_concurrent_sessions=101)
        with self.assertRaises(StreamingProtocolError):
            StreamingLimits(max_chunks_per_session=36_001)
        with self.assertRaises(StreamingProtocolError):
            StreamingLimits(max_events_per_session=100_001)
        with self.assertRaises(StreamingProtocolError):
            StreamingSessionRegistry(
                max_concurrent_sessions_per_tenant=4,
                max_retained_sessions_per_tenant=2,
            )


if __name__ == "__main__":
    unittest.main()

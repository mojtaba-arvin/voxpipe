"""Streaming protocol state, sequencing, and recovery contract tests."""
from __future__ import annotations

import unittest

from voxpipe.streaming.protocol import (
    ChunkEnvelope, SessionState, StreamingLimits, StreamingProtocolError, StreamingSession,
)

SESSION = "00000000-0000-4000-8000-000000000001"
CHUNK_A = "00000000-0000-4000-8000-000000000002"
CHUNK_B = "00000000-0000-4000-8000-000000000003"
SEGMENT = "00000000-0000-4000-8000-000000000004"


def chunk(sequence=0, start=0, digest="a"):
    return ChunkEnvelope(
        session_id=SESSION, chunk_id=CHUNK_A if sequence == 0 else CHUNK_B,
        sequence=sequence, start_ms=start, duration_ms=100, byte_length=3200,
        payload_sha256=digest * 64,
    )


def session():
    return StreamingSession(SESSION, 1000, 10000)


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

    def test_partial_and_final_events_are_distinguishable(self):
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

    def test_rejects_chunk_bounds_and_non_monotonic_timestamps(self):
        value = session()
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(ChunkEnvelope(
                SESSION, CHUNK_A, 0, 0, 1001, 3200, "a" * 64
            ), now_ms=1001)
        value.accept_chunk(chunk(), now_ms=1001)
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(1, 50, "b"), now_ms=1002)

    def test_cancel_and_expiry_are_terminal(self):
        value = session()
        value.cancel(now_ms=1001)
        self.assertEqual(value.state, SessionState.CANCELLED)
        with self.assertRaises(StreamingProtocolError):
            value.accept_chunk(chunk(), now_ms=1002)
        expired = session()
        with self.assertRaises(StreamingProtocolError):
            expired.accept_chunk(chunk(), now_ms=10000)
        self.assertEqual(expired.state, SessionState.EXPIRED)

    def test_limits_are_bounded(self):
        with self.assertRaises(StreamingProtocolError):
            StreamingLimits(max_chunk_bytes=MAX_INT := 2_000_000)


if __name__ == "__main__":
    unittest.main()

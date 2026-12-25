"""Contract and temporal invariant tests for conversation timelines."""

from __future__ import annotations

import unittest

from voxpipe.speech.conversation import (
    ConversationTimelineValidationError,
    validate_conversation_timeline,
)

ASSET = "00000000-0000-4000-8000-000000000001"
TRANSCRIPT = "00000000-0000-4000-8000-000000000002"
CONVERSATION = "00000000-0000-4000-8000-000000000003"
SPEAKER_A = "00000000-0000-4000-8000-000000000004"
SPEAKER_B = "00000000-0000-4000-8000-000000000005"
TURN_A = "00000000-0000-4000-8000-000000000006"
TURN_B = "00000000-0000-4000-8000-000000000007"
SEGMENT_A = "00000000-0000-4000-8000-000000000008"
SEGMENT_B = "00000000-0000-4000-8000-000000000009"
OVERLAP = "00000000-0000-4000-8000-000000000010"


def timeline() -> dict:
    return {
        "schema_version": "1.0.0",
        "conversation_id": CONVERSATION,
        "asset_id": ASSET,
        "transcript_id": TRANSCRIPT,
        "transcript_revision": 3,
        "duration_ms": 5000,
        "turns": [
            {"turn_id": TURN_A, "start_ms": 0, "end_ms": 2500, "speaker_id": SPEAKER_A, "speaker_state": "assigned", "confidence": 0.9, "source_segment_ids": [SEGMENT_A], "overlap_group_id": OVERLAP},
            {"turn_id": TURN_B, "start_ms": 1500, "end_ms": 3500, "speaker_id": SPEAKER_B, "speaker_state": "assigned", "confidence": 0.8, "source_segment_ids": [SEGMENT_B], "overlap_group_id": OVERLAP},
        ],
        "provenance": {"algorithm": "synthetic-fixture", "algorithm_version": "1", "source_audio_sha256": "a" * 64, "source_transcript_revision": 3},
        "created_at": "2026-12-25T12:00:00Z",
    }


class ConversationTimelineTests(unittest.TestCase):
    def test_accepts_explicit_cross_speaker_overlap(self):
        validate_conversation_timeline(timeline(), expected_asset_id=ASSET, expected_transcript_id=TRANSCRIPT, expected_transcript_revision=3, valid_speaker_ids={SPEAKER_A, SPEAKER_B}, valid_segment_ids={SEGMENT_A, SEGMENT_B})

    def test_rejects_unlabelled_cross_speaker_overlap(self):
        value = timeline()
        value["turns"][1]["overlap_group_id"] = None
        with self.assertRaisesRegex(ConversationTimelineValidationError, "share an explicit"):
            validate_conversation_timeline(value)

    def test_rejects_overlapping_turns_in_one_speaker_stream(self):
        value = timeline()
        value["turns"][1]["speaker_id"] = SPEAKER_A
        value["turns"][1]["overlap_group_id"] = None
        with self.assertRaisesRegex(ConversationTimelineValidationError, "speaker stream"):
            validate_conversation_timeline(value)

    def test_rejects_turn_outside_source_duration(self):
        value = timeline()
        value["turns"][1]["end_ms"] = 5001
        with self.assertRaisesRegex(ConversationTimelineValidationError, "within duration"):
            validate_conversation_timeline(value)

    def test_accepts_explicit_unknown_speaker(self):
        value = timeline()
        value["turns"] = [{"turn_id": TURN_A, "start_ms": 0, "end_ms": 1000, "speaker_id": None, "speaker_state": "unknown", "confidence": None, "source_segment_ids": [SEGMENT_A], "overlap_group_id": None}]
        validate_conversation_timeline(value)

    def test_rejects_speaker_id_on_unknown_turn(self):
        value = timeline()
        value["turns"][0]["speaker_state"] = "unknown"
        with self.assertRaisesRegex(ConversationTimelineValidationError, "must not claim"):
            validate_conversation_timeline(value)

    def test_rejects_stale_transcript_revision(self):
        with self.assertRaisesRegex(ConversationTimelineValidationError, "stale"):
            validate_conversation_timeline(timeline(), expected_transcript_revision=2)

    def test_rejects_unknown_source_segment(self):
        with self.assertRaisesRegex(ConversationTimelineValidationError, "outside the source transcript"):
            validate_conversation_timeline(timeline(), valid_segment_ids={SEGMENT_A})

    def test_rejects_singleton_overlap_group(self):
        value = timeline()
        value["turns"].pop()
        with self.assertRaisesRegex(ConversationTimelineValidationError, "at least two"):
            validate_conversation_timeline(value)

    def test_rejects_naive_timestamp(self):
        value = timeline()
        value["created_at"] = "2026-12-25T12:00:00"
        with self.assertRaisesRegex(ConversationTimelineValidationError, "timezone-aware"):
            validate_conversation_timeline(value)

    def test_rejects_non_monotonic_global_order(self):
        value = timeline()
        value["turns"] = list(reversed(value["turns"]))
        with self.assertRaisesRegex(ConversationTimelineValidationError, "globally ordered"):
            validate_conversation_timeline(value)

    def test_rejects_confidence_out_of_range(self):
        value = timeline()
        value["turns"][0]["confidence"] = 1.1
        with self.assertRaisesRegex(ConversationTimelineValidationError, "confidence"):
            validate_conversation_timeline(value)


if __name__ == "__main__":
    unittest.main()

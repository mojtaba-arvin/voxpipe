"""Deterministic tests for conversation timing annotations."""
from __future__ import annotations

import unittest

from voxpipe.speech.annotations import derive_timing_annotations

ASSET = "00000000-0000-4000-8000-000000000001"
TRANSCRIPT = "00000000-0000-4000-8000-000000000002"
CONVERSATION = "00000000-0000-4000-8000-000000000003"
SPEAKER_A = "00000000-0000-4000-8000-000000000004"
SPEAKER_B = "00000000-0000-4000-8000-000000000005"
TURN_A = "00000000-0000-4000-8000-000000000006"
TURN_B = "00000000-0000-4000-8000-000000000007"
SEGMENT_A = "00000000-0000-4000-8000-000000000008"
SEGMENT_B = "00000000-0000-4000-8000-000000000009"
TURN_C = "00000000-0000-4000-8000-000000000011"
SEGMENT_C = "00000000-0000-4000-8000-000000000012"
OVERLAP = "00000000-0000-4000-8000-000000000010"


def make_timeline(turns):
    return {
        "schema_version": "1.0.0",
        "conversation_id": CONVERSATION,
        "asset_id": ASSET,
        "transcript_id": TRANSCRIPT,
        "transcript_revision": 3,
        "duration_ms": 20_000,
        "turns": turns,
        "provenance": {
            "algorithm": "synthetic-fixture",
            "algorithm_version": "1",
            "source_audio_sha256": "a" * 64,
            "source_transcript_revision": 3,
        },
        "created_at": "2026-12-25T12:00:00Z",
    }


def make_turn(turn_id, segment_id, start, end, speaker_id, overlap=None):
    return {
        "turn_id": turn_id,
        "start_ms": start,
        "end_ms": end,
        "speaker_id": speaker_id,
        "speaker_state": "assigned" if speaker_id else "unknown",
        "source_segment_ids": [segment_id],
        "overlap_group_id": overlap,
    }


class ConversationTimingAnnotationTests(unittest.TestCase):
    def test_derives_pause_and_response_latency_in_milliseconds(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 1000, SPEAKER_A),
            make_turn(TURN_B, SEGMENT_B, 2000, 2600, SPEAKER_B),
            make_turn(TURN_C, SEGMENT_C, 3000, 3600, SPEAKER_A),
        ])
        annotations = derive_timing_annotations(value)
        pause = next(item for item in annotations if item["annotation_type"] == "pause")
        self.assertEqual(pause["duration_ms"], 2000)
        response = next(item for item in annotations if item["annotation_type"] == "response_latency")
        self.assertEqual(response["duration_ms"], 1000)
        self.assertEqual(response["unit"], "ms")
        self.assertEqual(response["availability"], "available")
        self.assertEqual(response["transcript_revision"], 3)

    def test_reports_cross_speaker_overlap_without_claiming_intent(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 2500, SPEAKER_A, OVERLAP),
            make_turn(TURN_B, SEGMENT_B, 1500, 3500, SPEAKER_B, OVERLAP),
        ])
        annotations = derive_timing_annotations(value)
        overlap = next(item for item in annotations if item["annotation_type"] == "overlap")
        self.assertEqual((overlap["start_ms"], overlap["end_ms"]), (1500, 2500))
        self.assertEqual(overlap["interpretation"], "temporal_overlap_only")
        self.assertEqual(overlap["overlap_kind"], "overlapping_entry")
        response = next(item for item in annotations if item["annotation_type"] == "response_latency")
        self.assertEqual(response["availability"], "unavailable")
        self.assertEqual(response["reason_code"], "OVERLAPPING_TURNS")

    def test_global_silence_is_distinct_from_speaker_pause(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 1000, SPEAKER_A),
            make_turn(TURN_B, SEGMENT_B, 2000, 2600, SPEAKER_B),
        ])
        annotations = derive_timing_annotations(value)
        silence = next(item for item in annotations if item["annotation_type"] == "silence")
        self.assertEqual((silence["start_ms"], silence["end_ms"]), (1000, 2000))
        self.assertEqual(silence["duration_ms"], 1000)

    def test_single_speaker_pause_has_no_response_latency(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 1000, SPEAKER_A),
            make_turn(TURN_B, SEGMENT_B, 1600, 2200, SPEAKER_A),
        ])
        annotations = derive_timing_annotations(value)
        self.assertTrue(any(item["annotation_type"] == "pause" for item in annotations))
        self.assertTrue(any(item["annotation_type"] == "silence" for item in annotations))
        self.assertFalse(any(item["annotation_type"] == "response_latency" for item in annotations))

    def test_short_clip_abstains_from_response_latency(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 200, SPEAKER_A),
            make_turn(TURN_B, SEGMENT_B, 300, 400, SPEAKER_B),
        ])
        value["duration_ms"] = 500
        response = next(
            item for item in derive_timing_annotations(value)
            if item["annotation_type"] == "response_latency"
        )
        self.assertEqual(response["availability"], "unavailable")
        self.assertEqual(response["reason_code"], "SHORT_CLIP")

    def test_unknown_speaker_abstains(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 1000, None),
            make_turn(TURN_B, SEGMENT_B, 1200, 1800, SPEAKER_B),
        ])
        response = next(
            item for item in derive_timing_annotations(value)
            if item["annotation_type"] == "response_latency"
        )
        self.assertEqual(response["availability"], "unavailable")
        self.assertEqual(response["reason_code"], "SPEAKER_UNAVAILABLE")

    def test_long_gap_abstains_instead_of_reporting_latency(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 1000, SPEAKER_A),
            make_turn(TURN_B, SEGMENT_B, 15000, 16000, SPEAKER_B),
        ])
        response = next(
            item for item in derive_timing_annotations(value)
            if item["annotation_type"] == "response_latency"
        )
        self.assertEqual(response["availability"], "unavailable")
        self.assertEqual(response["reason_code"], "GAP_EXCEEDS_BOUND")

    def test_output_is_deterministic(self):
        value = make_timeline([
            make_turn(TURN_A, SEGMENT_A, 0, 1000, SPEAKER_A),
            make_turn(TURN_B, SEGMENT_B, 2000, 2600, SPEAKER_B),
        ])
        self.assertEqual(derive_timing_annotations(value), derive_timing_annotations(value))

    def test_rejects_unbounded_configuration(self):
        value = make_timeline([make_turn(TURN_A, SEGMENT_A, 0, 1000, SPEAKER_A)])
        with self.assertRaises(ValueError):
            derive_timing_annotations(value, min_pause_ms=0)


if __name__ == "__main__":
    unittest.main()

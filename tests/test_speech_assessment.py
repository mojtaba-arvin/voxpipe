"""Conformance tests for conservative speech assessment features."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from voxpipe.speech.assessment import assess_speech_features
from voxpipe.speech.contracts import Transcript, TranscriptProvenance, TranscriptSegment, TranscriptSpeaker, TranscriptWord

ASSET = "00000000-0000-4000-8000-000000000001"
TRANSCRIPT = "00000000-0000-4000-8000-000000000002"
SPEAKER = "00000000-0000-4000-8000-000000000003"


def make_transcript(words, *, language="en-US"):
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    segment = TranscriptSegment(
        segment_id="00000000-0000-4000-8000-000000000004",
        start_ms=words[0].start_ms if words else 0,
        end_ms=words[-1].end_ms if words else 1000,
        text=" ".join(word.text for word in words) or "",
        speaker_id=SPEAKER, words=tuple(words),
    )
    return Transcript(
        transcript_id=TRANSCRIPT, asset_id=ASSET, language=language,
        text=segment.text, segments=(segment,) if words else (),
        speakers=(TranscriptSpeaker(SPEAKER),),
        provenance=TranscriptProvenance("fixture", "synthetic", "a" * 64, now),
        created_at=now,
    )


class SpeechAssessmentTests(unittest.TestCase):
    def test_reports_deterministic_timing_features(self):
        value = make_transcript([
            TranscriptWord(100, 300, "one", 0.9),
            TranscriptWord(350, 550, "two", 0.8),
            TranscriptWord(900, 1100, "three", 0.9),
        ])
        result = assess_speech_features(value, transcript_revision=2, duration_ms=2000, audio_quality="acceptable")
        features = {item["feature"]: item for item in result["features"]}
        self.assertEqual(features["speaking_rate"]["value"], 90.0)
        self.assertEqual(features["pause_count"]["value"], 1)
        self.assertEqual(features["pause_duration_median"]["value"], 350)
        self.assertEqual(features["pronunciation_evidence"]["availability"], "unavailable")
        self.assertEqual(result["transcript_revision"], 2)
        self.assertEqual(result["provider"], "fixture")
        self.assertEqual(result["model"], "synthetic")
        self.assertEqual(result["source_audio_sha256"], "a" * 64)
        self.assertEqual(features["speaking_rate"]["normalization"], "full_source_duration_minutes")
        self.assertEqual(features["pronunciation_evidence"]["reason_code"], "LANGUAGE_CAPABILITY_NOT_DECLARED")

    def test_english_disfluency_proxies_are_measured_without_scoring(self):
        value = make_transcript([
            TranscriptWord(100, 200, "um", 0.9),
            TranscriptWord(300, 400, "hello", 0.8),
            TranscriptWord(450, 550, "hello", 0.8),
        ])
        result = assess_speech_features(value, transcript_revision=1, duration_ms=3000)
        features = {item["feature"]: item for item in result["features"]}
        self.assertEqual(features["filler_count"]["availability"], "available")
        self.assertEqual(features["filler_count"]["value"], 1)
        self.assertEqual(features["filler_rate_per_minute"]["value"], 20.0)
        self.assertEqual(features["repetition_candidate_count"]["value"], 1)
        self.assertEqual(features["disfluency_evidence"]["availability"], "available")

    def test_unsupported_language_abstains_from_disfluency_proxies(self):
        value = make_transcript([
            TranscriptWord(100, 200, "um"), TranscriptWord(300, 400, "hello"),
            TranscriptWord(450, 550, "hello"),
        ], language="xx")
        result = assess_speech_features(value, transcript_revision=1, duration_ms=3000)
        features = {item["feature"]: item for item in result["features"]}
        self.assertEqual(features["filler_count"]["availability"], "unavailable")
        self.assertEqual(features["filler_count"]["reason_code"], "UNSUPPORTED_LANGUAGE")
        self.assertEqual(features["disfluency_evidence"]["availability"], "unavailable")
        self.assertEqual(features["pronunciation_evidence"]["availability"], "unavailable")

    def test_low_quality_audio_abstains_from_timing_scores(self):
        value = make_transcript([
            TranscriptWord(100, 300, "one"), TranscriptWord(350, 550, "two"),
            TranscriptWord(600, 800, "three"),
        ])
        result = assess_speech_features(value, transcript_revision=1, duration_ms=2000, audio_quality="low")
        features = {item["feature"]: item for item in result["features"]}
        self.assertEqual(features["speaking_rate"]["reason_code"], "LOW_AUDIO_QUALITY")
        self.assertIsNone(features["speaking_rate"]["value"])

    def test_short_clip_is_explicitly_unavailable(self):
        value = make_transcript([TranscriptWord(100, 200, "one"), TranscriptWord(250, 350, "two")])
        result = assess_speech_features(value, transcript_revision=1, duration_ms=500)
        feature = next(item for item in result["features"] if item["feature"] == "speaking_rate")
        self.assertEqual(feature["reason_code"], "SHORT_CLIP")

    def test_missing_word_alignment_is_unavailable(self):
        now = datetime(2026, 12, 25, tzinfo=timezone.utc)
        value = Transcript(
            transcript_id=TRANSCRIPT, asset_id=ASSET, language="en-US", text="unsegmented words",
            segments=(TranscriptSegment("00000000-0000-4000-8000-000000000004", 0, 1500,
                                        "unsegmented words", speaker_id=SPEAKER),),
            speakers=(TranscriptSpeaker(SPEAKER),),
            provenance=TranscriptProvenance("fixture", "synthetic", "a" * 64, now),
            created_at=now,
        )
        result = assess_speech_features(value, transcript_revision=1, duration_ms=2000)
        features = {item["feature"]: item for item in result["features"]}
        self.assertEqual(features["articulation_rate"]["reason_code"], "WORD_ALIGNMENT_UNAVAILABLE")
        self.assertEqual(features["pause_count"]["reason_code"], "WORD_ALIGNMENT_UNAVAILABLE")
        self.assertEqual(features["pronunciation_evidence"]["reason_code"], "LANGUAGE_CAPABILITY_NOT_DECLARED")

    def test_empty_silence_has_no_rate(self):
        now = datetime(2026, 12, 25, tzinfo=timezone.utc)
        value = Transcript(
            transcript_id=TRANSCRIPT, asset_id=ASSET, language="en-US", text="", segments=(), speakers=(),
            provenance=TranscriptProvenance("fixture", "synthetic", "a" * 64, now),
            created_at=now,
        )
        result = assess_speech_features(value, transcript_revision=1, duration_ms=5000)
        feature = next(item for item in result["features"] if item["feature"] == "speaking_rate")
        self.assertEqual(feature["reason_code"], "INSUFFICIENT_WORDS")

    def test_unassigned_speakers_abstain_from_pause_and_repetition_distribution(self):
        now = datetime(2026, 12, 25, tzinfo=timezone.utc)
        words = (
            TranscriptWord(100, 300, "one"),
            TranscriptWord(500, 700, "two"),
            TranscriptWord(900, 1100, "three"),
        )
        segment = TranscriptSegment(
            "00000000-0000-4000-8000-000000000004", 100, 1100,
            "one two three", speaker_id=None, words=words,
        )
        value = Transcript(
            transcript_id=TRANSCRIPT, asset_id=ASSET, language="en-US",
            text="one two three", segments=(segment,), speakers=(),
            provenance=TranscriptProvenance("fixture", "synthetic", "a" * 64, now),
            created_at=now,
        )
        result = assess_speech_features(value, transcript_revision=1, duration_ms=2000)
        features = {item["feature"]: item for item in result["features"]}
        self.assertEqual(features["speaking_rate"]["availability"], "available")
        self.assertEqual(features["pause_count"]["availability"], "unavailable")
        self.assertEqual(features["pause_count"]["reason_code"], "SPEAKER_UNAVAILABLE")
        self.assertEqual(features["repetition_candidate_count"]["reason_code"], "SPEAKER_UNAVAILABLE")

    def test_rejects_invalid_quality_and_bounds(self):
        value = make_transcript([
            TranscriptWord(100, 300, "one"), TranscriptWord(350, 550, "two"),
            TranscriptWord(600, 800, "three"),
        ])
        with self.assertRaises(ValueError):
            assess_speech_features(value, transcript_revision=1, duration_ms=2000, audio_quality="bad")
        with self.assertRaises(ValueError):
            assess_speech_features(value, transcript_revision=1, duration_ms=2000, min_pause_ms=0)


if __name__ == "__main__":
    unittest.main()

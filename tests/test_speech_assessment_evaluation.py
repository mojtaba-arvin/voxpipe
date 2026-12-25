"""Reproducibility and privacy tests for speech assessment evaluation."""
from __future__ import annotations

import unittest

from voxpipe.speech.evaluation import evaluate_speech_assessment


class SpeechAssessmentEvaluationTests(unittest.TestCase):
    def test_runs_are_deterministic_for_same_commit_and_environment(self):
        first = evaluate_speech_assessment(commit_sha="abc123")
        second = evaluate_speech_assessment(commit_sha="abc123")
        self.assertEqual(first, second)
        self.assertEqual(first["protocol_version"], "1.0.0")
        self.assertEqual(first["run_id"], second["run_id"])

    def test_reports_abstentions_and_aggregate_only_privacy_boundary(self):
        result = evaluate_speech_assessment(commit_sha="abc123")
        self.assertEqual(result["input_manifest"]["sample_count"], 7)
        self.assertTrue(result["privacy"]["aggregate_only"])
        self.assertFalse(result["privacy"]["raw_audio_included"])
        self.assertFalse(result["privacy"]["transcript_text_included"])
        self.assertFalse(result["quality_boundary"]["natural_speech_accuracy_claim"])
        self.assertGreater(result["feature_metrics"]["speaking_rate"]["unavailable_count"], 0)
        self.assertGreater(result["feature_metrics"]["pronunciation_evidence"]["unavailable_count"], 0)
        self.assertIn("SHORT_CLIP", result["feature_metrics"]["speaking_rate"]["unavailable_reason_counts"])


if __name__ == "__main__":
    unittest.main()

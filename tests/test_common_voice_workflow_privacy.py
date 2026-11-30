from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CommonVoiceWorkflowPrivacyTests(unittest.TestCase):
    def test_full_archive_job_is_restricted_to_trusted_execution_contexts(self):
        workflow = (ROOT / ".github" / "workflows" / "eval.yml").read_text(
            encoding="utf-8"
        )
        job = workflow.split("  common-voice-asr:", 1)[1].split("  tts-overlap:", 1)[0]
        condition = next(line for line in job.splitlines() if line.strip().startswith("if:"))
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.run_common_voice_asr", condition)
        self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/fix/issue-236-lid-diagnostics-manifest'", condition)
        self.assertIn(
            "github.event.pull_request.head.repo.full_name == github.repository",
            condition,
        )
        self.assertIn(
            "github.event.pull_request.head.ref == 'fix/issue-236-lid-diagnostics-manifest'",
            condition,
        )
        self.assertNotIn("inputs.run_common_voice_asr ||", condition)

    def test_common_voice_artifact_contains_only_aggregate_reports(self):
        workflow = (ROOT / ".github" / "workflows" / "common-voice-asr.yml").read_text(
            encoding="utf-8"
        )
        artifact_step = workflow.split(
            "      - name: Upload aggregate metrics and provenance only", 1
        )[1].split("      - name:", 1)[0]
        self.assertIn("eval/artifacts/issue47/common_voice_archive.json", artifact_step)
        self.assertIn("eval/artifacts/issue47/qwen3_asr_persian.json", artifact_step)
        self.assertIn("eval/artifacts/issue47/alignment_cv.json", artifact_step)
        self.assertIn("eval/artifacts/issue47/speaker_segments.json", artifact_step)
        self.assertIn("--intermediate-dir \"$RUNNER_TEMP/voxpipe-qwen-alignment-input\"", workflow)
        self.assertIn("--candidate-scan-limit 100", workflow)
        self.assertIn("Run Persian WhisperX forced alignment on the exact Qwen hypotheses", workflow)
        self.assertIn("Remove the full archive before WhisperX runtime installation", workflow)
        self.assertLess(
            workflow.index("Remove the full archive before WhisperX runtime installation"),
            workflow.index("Run Persian WhisperX forced alignment on the exact Qwen hypotheses"),
        )
        self.assertIn("Remove temporary full publisher archive and alignment intermediates", workflow)
        self.assertLess(
            workflow.index("Remove temporary full publisher archive and alignment intermediates"),
            workflow.index("Upload aggregate metrics and provenance only"),
        )
        self.assertIn('rm -rf "$RUNNER_TEMP/voxpipe-qwen-alignment-input"', workflow)
        self.assertNotIn("alignment_input.jsonl", artifact_step)
        self.assertNotIn("predictions.jsonl", artifact_step)
        self.assertNotIn("words.json", artifact_step)


if __name__ == "__main__":
    unittest.main()

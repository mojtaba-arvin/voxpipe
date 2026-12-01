from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]


class CommonVoiceDispatchGuardTests(unittest.TestCase):
    def test_full_archive_job_requires_explicit_manual_dispatch(self):
        workflow = (ROOT / ".github" / "workflows" / "eval.yml").read_text(
            encoding="utf-8"
        )
        job = workflow.split("  common-voice-asr:", 1)[1].split("  tts-overlap:", 1)[0]
        condition = next(line for line in job.splitlines() if line.strip().startswith("if:"))
        self.assertEqual(
            condition.strip(),
            "if: ${{ github.event_name == 'workflow_dispatch' && inputs.run_common_voice_asr }}",
        )
        self.assertNotIn("github.event_name == 'push'", condition)
        self.assertNotIn("github.event_name == 'pull_request'", condition)
        self.assertIn("MDC_API_KEY: ${{ secrets.MDC_API_KEY }}", job)


if __name__ == "__main__":
    unittest.main()

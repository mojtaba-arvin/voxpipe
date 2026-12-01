"""Tests for required-check aggregate failure propagation."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_required_jobs.py"
sys.path.insert(0, str(ROOT / "scripts"))
from check_required_jobs import REQUIRED_JOBS, failed_jobs  # noqa: E402


def successful_needs() -> dict:
    needs = {name: {"result": "success"} for name in REQUIRED_JOBS}
    needs["changes"] = {
        "result": "success",
        "outputs": {
            "python": "true", "go": "true", "workflows": "true",
            "observability": "true", "postgres": "true", "telemetry": "true",
        },
    }
    return needs


class RequiredJobGateTests(unittest.TestCase):
    def test_accepts_all_successful_required_jobs(self) -> None:
        self.assertEqual(failed_jobs(successful_needs(), event_name="pull_request"), [])

    def test_commit_message_failure_propagates_on_pull_request(self) -> None:
        needs = successful_needs()
        needs["commit-message"] = {"result": "failure"}
        self.assertIn("commit-message: failure", failed_jobs(needs, event_name="pull_request"))

    def test_skipped_commit_message_fails_closed_on_pull_request(self) -> None:
        needs = successful_needs()
        needs["commit-message"] = {"result": "skipped"}
        self.assertIn("commit-message: skipped", failed_jobs(needs, event_name="pull_request"))

    def test_skipped_commit_message_is_allowed_only_outside_pull_request(self) -> None:
        needs = successful_needs()
        needs["commit-message"] = {"result": "skipped"}
        self.assertEqual(failed_jobs(needs, event_name="push"), [])


    def test_scoped_jobs_may_skip_only_when_classifier_excludes_area(self) -> None:
        needs = successful_needs()
        needs["go"] = {"result": "skipped"}
        needs["changes"]["outputs"]["go"] = "false"
        self.assertEqual(failed_jobs(needs, event_name="pull_request"), [])
        needs["changes"]["outputs"]["go"] = "true"
        self.assertIn(
            "go: skipped although classifier selected go='true'",
            failed_jobs(needs, event_name="pull_request"),
        )

    def test_required_wrapper_failure_propagates(self) -> None:
        needs = successful_needs()
        needs["observability-required"] = {"result": "failure"}
        self.assertIn("observability-required: failure", failed_jobs(needs, event_name="pull_request"))

    def test_runtime_failure_and_missing_or_unexpected_jobs_fail(self) -> None:
        needs = successful_needs()
        needs["go"] = {"result": "cancelled"}
        del needs["telemetry-stack"]
        needs["unreviewed-job"] = {"result": "success"}
        failures = failed_jobs(needs, event_name="pull_request")
        self.assertIn("go: cancelled", failures)
        self.assertIn("missing required job result: telemetry-stack", failures)
        self.assertIn("unexpected job result: unreviewed-job", failures)

    def test_malformed_job_result_fails_closed(self) -> None:
        needs = successful_needs()
        needs["python-tests"] = {"status": "success"}
        self.assertTrue(any("python-tests" in item for item in failed_jobs(needs, event_name="pull_request")))
        needs["python-tests"] = {"result": {"unexpected": "object"}}
        self.assertTrue(any("python-tests" in item for item in failed_jobs(needs, event_name="pull_request")))

    def test_cli_fails_on_malformed_json_and_passes_complete_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "needs.json"
            path.write_text("{", encoding="utf-8")
            failed = subprocess.run(
                [sys.executable, str(SCRIPT), "--needs-file", str(path), "--event", "pull_request"],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(failed.returncode, 0)
            path.write_text(json.dumps(successful_needs()), encoding="utf-8")
            passed = subprocess.run(
                [sys.executable, str(SCRIPT), "--needs-file", str(path), "--event", "pull_request"],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(passed.returncode, 0, passed.stderr)


if __name__ == "__main__":
    unittest.main()

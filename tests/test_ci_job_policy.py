"""Regression tests for the required CI result aggregator."""

import unittest

from scripts.check_required_jobs import failed_jobs


def required_results(**overrides):
    names = {
        "changes",
        "commit-message",
        "python-tests",
        "go",
        "workflow-lint",
        "observability",
        "postgres-backup-restore",
        "telemetry-stack",
        "go-required",
        "observability-required",
        "postgres-backup-restore-required",
        "telemetry-stack-required",
    }
    values = {name: {"result": "success"} for name in names}
    values["changes"] = {
        "result": "success",
        "outputs": {
            "python": "true",
            "go": "true",
            "workflows": "true",
            "observability": "true",
            "postgres": "true",
            "telemetry": "true",
        },
    }
    for name, result in overrides.items():
        values[name] = {**values.get(name, {}), "result": result}
    return values


class RequiredCIJobPolicyTests(unittest.TestCase):
    def test_scoped_jobs_may_be_skipped_when_not_affected(self):
        needs = required_results(
            **{
                "python-tests": "skipped",
                "go": "skipped",
                "workflow-lint": "skipped",
                "observability": "skipped",
                "postgres-backup-restore": "skipped",
                "telemetry-stack": "skipped",
            }
        )
        needs["changes"]["outputs"] = {
            "python": "false",
            "go": "false",
            "workflows": "false",
            "observability": "false",
            "postgres": "false",
            "telemetry": "false",
        }
        self.assertEqual(failed_jobs(needs, event_name="pull_request"), [])

    def test_classifier_must_succeed(self):
        self.assertIn(
            "changes: failure",
            failed_jobs(required_results(changes="failure"), event_name="pull_request"),
        )

    def test_selected_job_failure_still_fails_aggregate(self):
        self.assertIn(
            "python-tests: failure",
            failed_jobs(
                required_results(**{"python-tests": "failure"}),
                event_name="pull_request",
            ),
        )

    def test_commit_message_may_be_skipped_outside_pull_requests(self):
        self.assertEqual(
            failed_jobs(
                required_results(**{"commit-message": "skipped"}),
                event_name="push",
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()

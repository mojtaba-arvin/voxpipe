"""Regression tests for the required CI result aggregator."""

from scripts.check_required_jobs import failed_jobs


def required_results(**overrides):
    names = {
        "changes",
        "commit-message",
        "python-tests",
        "go",
        "observability",
        "postgres-backup-restore",
        "telemetry-stack",
    }
    values = {name: {"result": "success"} for name in names}
    values.update({name: {"result": result} for name, result in overrides.items()})
    return values


def test_scoped_jobs_may_be_skipped_when_not_affected():
    needs = required_results(
        **{
            "python-tests": "skipped",
            "go": "skipped",
            "observability": "skipped",
            "postgres-backup-restore": "skipped",
            "telemetry-stack": "skipped",
        }
    )
    assert failed_jobs(needs, event_name="pull_request") == []


def test_classifier_must_succeed():
    assert "changes: failure" in failed_jobs(
        required_results(changes="failure"), event_name="pull_request"
    )


def test_selected_job_failure_still_fails_aggregate():
    assert "python-tests: failure" in failed_jobs(
        required_results(**{"python-tests": "failure"}), event_name="pull_request"
    )


def test_commit_message_may_be_skipped_outside_pull_requests():
    assert failed_jobs(
        required_results(**{"commit-message": "skipped"}), event_name="push"
    ) == []

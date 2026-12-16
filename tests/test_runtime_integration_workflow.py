"""Regression tests for PR runtime-integration check emission."""

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "runtime-integration.yml"


class RuntimeIntegrationWorkflowTriggerTests(unittest.TestCase):
    def test_pull_requests_always_emit_runtime_integration_checks(self) -> None:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        pull_start = workflow.index("  pull_request:\n")
        workflow_dispatch_start = workflow.index("  workflow_dispatch:\n", pull_start)
        pull_request = workflow[pull_start:workflow_dispatch_start]

        self.assertIn("ready_for_review", pull_request)
        self.assertNotRegex(pull_request, r"(?m)^\s+paths:")

    def test_weekly_schedule_is_removed(self) -> None:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotIn("  schedule:\\n", workflow)

    def test_main_push_runtime_checks_remain_path_scoped(self) -> None:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        push_start = workflow.index("  push:\n")
        pull_start = workflow.index("  pull_request:\n", push_start)
        push = workflow[push_start:pull_start]

        self.assertRegex(push, r"(?m)^\s+paths:")


if __name__ == "__main__":
    unittest.main()

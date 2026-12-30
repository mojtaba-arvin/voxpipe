import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "bootstrap-cancel-closed-pr-runs.yml"


class CancelClosedPrRunsWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["cancel-closed-pr-runs"]["steps"]
        cls.script = next(step["with"]["script"] for step in steps if "with" in step)

    def test_matches_closed_pr_runs_without_pull_request_metadata(self):
        self.assertIn("run.pull_requests", self.script)
        self.assertIn("run.head_repository?.full_name === headRepository", self.script)
        self.assertIn("run.head_branch === headRef", self.script)
        self.assertIn("run.head_sha === headSha", self.script)
        self.assertIn("run.created_at >= createdAt", self.script)
        self.assertIn("run.created_at <= closedAt", self.script)

    def test_only_ignores_cancel_conflict_after_rechecking_completed_state(self):
        self.assertIn("if (error.status !== 409)", self.script)
        self.assertIn("github.rest.actions.getWorkflowRun", self.script)
        self.assertIn('latestRun.data.status !== "completed"', self.script)
        self.assertIn("throw error;", self.script)


if __name__ == "__main__":
    unittest.main()

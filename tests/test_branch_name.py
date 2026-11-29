"""Black-box tests for the VoxPipe branch-name contract."""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = SOURCE_ROOT / "scripts" / "validate_branch_name.py"


class ValidateBranchNameTests(unittest.TestCase):
    def run_validator(self, branch_name: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(VALIDATOR), branch_name],
            cwd=SOURCE_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_accepts_main(self) -> None:
        result = self.run_validator("main")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_accepts_each_allowed_type(self) -> None:
        for branch_type in (
            "feat",
            "fix",
            "test",
            "docs",
            "refactor",
            "perf",
            "ci",
            "build",
            "chore",
            "audit",
            "quality",
        ):
            with self.subTest(branch_type=branch_type):
                result = self.run_validator(
                    f"{branch_type}/issue-236-valid-branch-name"
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_legacy_and_untyped_names(self) -> None:
        for branch_name in (
            "feature/report-contract",
            "feat/audio-ingestion-contract",
            "docs/deepgram-provider-status",
            "dependabot/go_modules/example-1.2.3",
        ):
            with self.subTest(branch_name=branch_name):
                result = self.run_validator(branch_name)
                self.assertEqual(result.returncode, 1)
                self.assertIn("invalid VoxPipe branch name", result.stderr)

    def test_rejects_malformed_issue_references_and_slugs(self) -> None:
        for branch_name in (
            "feat/issue-/report-contract",
            "feat/issue-236",
            "feat/issue-236-",
            "feat/issue-236--report",
            "feat/issue-236-report--contract",
            "feat/issue-236-report_contract",
            "feat/issue-236-Report",
            "feat/issue-236-report/extra",
            "Feat/issue-236-report",
            "feat/issue-236-report.",
        ):
            with self.subTest(branch_name=branch_name):
                result = self.run_validator(branch_name)
                self.assertEqual(result.returncode, 1)

    def test_rejects_newline_and_whitespace(self) -> None:
        for branch_name in (
            "main\n",
            " feat/issue-236-report",
            "feat/issue-236-report ",
        ):
            with self.subTest(branch_name=repr(branch_name)):
                result = self.run_validator(branch_name)
                self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()

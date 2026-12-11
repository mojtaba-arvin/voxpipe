"""Contract tests for Gateway-correlated release-candidate dispatch."""

from __future__ import annotations

import unittest
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = SOURCE_ROOT / ".github" / "workflows" / "release-candidate.yml"


class ReleaseCandidateDispatchContractTests(unittest.TestCase):
    def test_run_name_contains_gateway_request_id(self) -> None:
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            content,
            r"(?m)^run-name:.*\$\{\{\s*inputs\.request_id\s*\}\}",
        )

    def test_workflow_dispatch_declares_request_id_input(self) -> None:
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "  workflow_dispatch:\n    inputs:\n      request_id:\n",
            content,
        )

    def test_workflow_call_declares_optional_request_id_input(self) -> None:
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            '  workflow_call:\n    inputs:\n      request_id:\n'
            '        description: Gateway correlation identifier\n'
            '        required: false\n        type: string\n        default: ""',
            content,
        )


if __name__ == "__main__":
    unittest.main()

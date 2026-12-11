"""Contract tests for Gateway-correlated OCI security preflight dispatch."""

from __future__ import annotations

import unittest
from pathlib import Path


SOURCE_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = SOURCE_ROOT / ".github" / "workflows" / "oci-security-preflight.yml"


class OciSecurityPreflightDispatchContractTests(unittest.TestCase):
    def test_run_name_contains_gateway_request_id(self) -> None:
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            content,
            r"(?m)^run-name:.*\$\{\{\s*inputs\.request_id\s*\}\}",
        )

    def test_workflow_dispatch_requires_request_id_input(self) -> None:
        content = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn(
            "  workflow_dispatch:\n    inputs:\n      request_id:\n",
            content,
        )
        self.assertRegex(content, r"(?ms)^      request_id:.*?^        required: true$")


if __name__ == "__main__":
    unittest.main()

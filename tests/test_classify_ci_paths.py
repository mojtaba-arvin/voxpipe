"""Regression tests for the CI path classifier's repository-governance scope."""

from __future__ import annotations

import unittest

from scripts.classify_ci_paths import classify_validate_paths


class ClassifyValidatePathsTests(unittest.TestCase):
    def test_repository_contract_inputs_select_python_validation(self) -> None:
        paths = (
            "AGENTS.md",
            "README.md",
            "docs/ROADMAP.md",
            "docs/architecture/overview.md",
            "docs/architecture/audio-intelligence-capability-architecture.md",
            "docs/operations/agent-execution-protocol.md",
            "planning/WORK_ITEMS.json",
            ".agents/skills/voxpipe-task-execution/SKILL.md",
            ".codex/config.toml",
            ".github/agent-capabilities.md",
            ".github/agent-gateway.json",
            ".github/agent-gateway-skill.json",
            ".codex/agents/security-reviewer.toml",
        )
        for path in paths:
            with self.subTest(path=path):
                self.assertTrue(classify_validate_paths([path])["python"])

    def test_unrelated_markdown_does_not_force_runtime_integration(self) -> None:
        flags = classify_validate_paths(["docs/guides/local-development.md"])
        self.assertFalse(flags["python"])
        self.assertFalse(flags["go"])
        self.assertFalse(flags["postgres"])

    def test_classifier_and_validator_changes_select_python(self) -> None:
        for path in ("scripts/classify_ci_paths.py", "scripts/validate_repo.py", "tests/test_validate_repo.py"):
            with self.subTest(path=path):
                self.assertTrue(classify_validate_paths([path])["python"])

    def test_go_sdk_and_generation_paths_select_go_validation(self) -> None:
        for path in (
            "sdk/go/client.go",
            "sdk/go/generated/ingestion/client.gen.go",
            "scripts/generate_go_sdk.sh",
        ):
            with self.subTest(path=path):
                self.assertTrue(classify_validate_paths([path])["go"])


if __name__ == "__main__":
    unittest.main()

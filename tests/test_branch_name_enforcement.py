"""Regression tests for the read-only branch-name event detector."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any

SOURCE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE_ROOT / "scripts"))

from enforce_branch_name import enforce_created_ref  # noqa: E402


class DependabotBranchExemptionTests(unittest.TestCase):
    repository = "mojtaba-arvin/voxpipe"
    token = "test-token"
    sha = "a" * 40

    def test_accepts_dependabot_branch_create_from_bot_sender(self) -> None:
        event = {
            "repository": {"default_branch": "main"},
            "ref_type": "branch",
            "ref": "dependabot/pip/example-2.0.0",
            "sender": {"login": "dependabot[bot]"},
        }
        self.assertEqual(
            enforce_created_ref(event, self.repository, self.token),
            0,
        )

    def test_accepts_dependabot_pull_request_from_bot_author(self) -> None:
        event = {
            "repository": {"default_branch": "main"},
            "pull_request": {
                "head": {
                    "ref": "dependabot/pip/example-2.0.0",
                    "sha": self.sha,
                },
                "user": {"login": "dependabot[bot]"},
            },
        }
        self.assertEqual(
            enforce_created_ref(
                event, self.repository, self.token, event_name="pull_request"
            ),
            0,
        )

    def test_rejects_human_pull_request_using_dependabot_prefix(self) -> None:
        event = {
            "repository": {"default_branch": "main"},
            "pull_request": {
                "head": {
                    "ref": "dependabot/pip/example-2.0.0",
                    "sha": self.sha,
                },
                "user": {"login": "human-contributor"},
            },
        }
        self.assertEqual(
            enforce_created_ref(
                event, self.repository, self.token, event_name="pull_request"
            ),
            1,
        )

    def test_rejects_bot_pull_request_with_non_dependabot_prefix(self) -> None:
        event = {
            "repository": {"default_branch": "main"},
            "pull_request": {
                "head": {"ref": "feature/unsafe-name", "sha": self.sha},
                "user": {"login": "dependabot[bot]"},
            },
        }
        self.assertEqual(
            enforce_created_ref(
                event, self.repository, self.token, event_name="pull_request"
            ),
            1,
        )

    def test_rejects_human_branch_create_using_dependabot_prefix(self) -> None:
        event = {
            "repository": {"default_branch": "main"},
            "ref_type": "branch",
            "ref": "dependabot/pip/example-2.0.0",
            "sender": {"login": "human-contributor"},
        }

        def read_ref(method: str, path: str, repository: str, token: str) -> dict[str, Any]:
            self.assertEqual(method, "GET")
            return {
                "ref": "refs/heads/dependabot/pip/example-2.0.0",
                "object": {"sha": self.sha},
            }

        self.assertEqual(
            enforce_created_ref(
                event, self.repository, self.token, request_fn=read_ref
            ),
            1,
        )

    def test_rejects_bot_create_for_non_dependabot_prefix(self) -> None:
        event = {
            "repository": {"default_branch": "main"},
            "ref_type": "branch",
            "ref": "feature/unsafe-name",
            "sender": {"login": "dependabot[bot]"},
        }

        def read_ref(method: str, path: str, repository: str, token: str) -> dict[str, Any]:
            self.assertEqual(method, "GET")
            return {
                "ref": "refs/heads/feature/unsafe-name",
                "object": {"sha": self.sha},
            }

        self.assertEqual(
            enforce_created_ref(
                event, self.repository, self.token, request_fn=read_ref
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()

"""Tests for the VoxPipe commit-message policy validator."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "scripts" / "check_commit_message.py"
sys.path.insert(0, str(ROOT / "scripts"))
from check_commit_message import load_commit_messages, validate_message  # noqa: E402


class CommitMessageTests(unittest.TestCase):
    def test_accepts_scoped_and_unscoped_headers(self) -> None:
        self.assertEqual(validate_message("feat(api): add transcript search"), [])
        self.assertEqual(validate_message("ci: validate pull requests"), [])

    def test_accepts_existing_voxpipe_types(self) -> None:
        for message in (
            "eval(speech): validate aggregate metrics",
            "research(lid): record calibration results",
            "ops(workflows): document safe shutdown",
            "style(api): format response model",
        ):
            with self.subTest(message=message):
                self.assertEqual(validate_message(message), [])

    def test_rejects_unknown_type(self) -> None:
        self.assertTrue(any("unsupported type" in e for e in validate_message("update(api): fix route")))

    def test_rejects_uppercase_or_invalid_scope(self) -> None:
        self.assertTrue(validate_message("Feat(api): add route"))
        self.assertTrue(validate_message("feat(API-Core): add route"))

    def test_rejects_uppercase_summary(self) -> None:
        self.assertTrue(validate_message("feat(api): Add route"))

    def test_rejects_subject_over_100_characters(self) -> None:
        self.assertTrue(any("maximum is 100" in e for e in validate_message(
            "feat(api): " + "a" * 90
        )))

    def test_rejects_trailing_period_and_whitespace(self) -> None:
        self.assertTrue(validate_message("feat(api): add route."))
        self.assertTrue(validate_message("feat(api): add route "))
        self.assertEqual(validate_message("feat(api): add route\n"), [])

    def test_breaking_change_requires_nonempty_footer(self) -> None:
        self.assertTrue(validate_message("feat(api)!: remove field"))
        valid = "feat(api)!: remove field\n\nBREAKING CHANGE: clients must use the replacement"
        self.assertEqual(validate_message(valid), [])
        self.assertTrue(validate_message("feat(api): remove field\n\nBREAKING CHANGE:"))

    def test_breaking_footer_requires_blank_line(self) -> None:
        self.assertTrue(validate_message("feat(api): change field\nBREAKING CHANGE: migrate clients"))

    def test_commit_api_loader_flattens_all_pages_and_fails_closed(self) -> None:
        payload = [
            [{"sha": "a" * 40, "commit": {"message": "fix(api): preserve retries"}, "parents": [{}]}],
            [{"sha": "b" * 40, "commit": {"message": "Merge main into branch"}, "parents": [{}, {}]}],
        ]
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "commits.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            commits = load_commit_messages(path)
            self.assertEqual(len(commits), 2)
            path.write_text("[]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_commit_messages(path)
            path.write_text(json.dumps([[{"commit": {}}]]), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_commit_messages(path)

    def test_local_hook_accepts_valid_and_rejects_invalid_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".githooks").mkdir()
            (root / "scripts").mkdir()
            shutil.copy2(ROOT / ".githooks" / "commit-msg", root / ".githooks" / "commit-msg")
            shutil.copy2(VALIDATOR, root / "scripts" / "check_commit_message.py")
            commands = (
                ("init", "-q"),
                ("config", "core.hooksPath", ".githooks"),
                ("config", "user.name", "VoxPipe Test"),
                ("config", "user.email", "voxpipe-test@example.invalid"),
            )
            for command in commands:
                subprocess.run(["git", *command], cwd=root, check=True, capture_output=True, text=True)
            valid = subprocess.run(
                ["git", "commit", "--allow-empty", "-m", "fix(api): preserve retries"],
                cwd=root, check=False, capture_output=True, text=True,
            )
            self.assertEqual(valid.returncode, 0, valid.stderr)
            invalid = subprocess.run(
                ["git", "commit", "--allow-empty", "-m", "updates"],
                cwd=root, check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("header must match", invalid.stderr)

    def test_cli_validates_pr_title_and_every_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "commits.json"
            path.write_text(json.dumps([[
                {"sha": "a" * 40, "commit": {"message": "fix(api): preserve retries"}, "parents": [{}]},
                {"sha": "b" * 40, "commit": {"message": "Merge main into branch"}, "parents": [{}, {}]},
            ]]), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(VALIDATOR), "--pr-title", "fix(api): preserve retries",
                 "--commits-json", str(path)],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run(
                [sys.executable, str(VALIDATOR), "--pr-title", "Invalid title",
                 "--commits-json", str(path)],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PR title", result.stderr)
            path.write_text(json.dumps([[
                {"sha": "c" * 40, "commit": {"message": "fix(api): preserve retries"}, "parents": [{}]},
                {"sha": "d" * 40, "commit": {"message": "updates"}, "parents": [{}]},
            ]]), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(VALIDATOR), "--pr-title", "fix(api): preserve retries",
                 "--commits-json", str(path)],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("commit dddddddddddd", result.stderr)


if __name__ == "__main__":
    unittest.main()

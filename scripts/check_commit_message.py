#!/usr/bin/env python3
"""Validate VoxPipe commit messages and pull-request commit subjects."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ALLOWED_TYPES = {
    "feat", "fix", "docs", "refactor", "test", "build", "ci", "chore",
    "perf", "revert", "eval", "research", "ops", "style", "security",
}
HEADER = re.compile(
    r"^(?P<type>[a-z][a-z0-9-]*)"
    r"(?:\((?P<scope>[a-z0-9]+(?:-[a-z0-9]+)*)\))?"
    r"(?P<breaking>!)?: (?P<summary>\S.*)$"
)


def validate_message(message: str, *, label: str = "commit message",
                     require_breaking_footer: bool = True) -> list[str]:
    """Return deterministic policy violations for a complete message."""
    errors: list[str] = []
    if not isinstance(message, str) or not message:
        return [f"{label}: message is empty"]
    lines = message.splitlines()
    subject = lines[0] if lines else ""
    if subject != subject.strip():
        errors.append(f"{label}: header leading or trailing whitespace is not allowed")
    match = HEADER.fullmatch(subject)
    if not match:
        errors.append(f"{label}: header must match '<type>(<scope>)!: <summary>'")
        return errors
    if match.group("type") not in ALLOWED_TYPES:
        errors.append(f"{label}: unsupported type {match.group('type')!r}")
    if len(subject) > 100:
        errors.append(f"{label}: subject is {len(subject)} characters; maximum is 100")
    summary = match.group("summary")
    if not re.match(r"^[a-z0-9]", summary):
        errors.append(f"{label}: summary must start with a lowercase letter or digit")
    if subject.endswith("."):
        errors.append(f"{label}: subject must not end with a period")

    footer_indexes = [i for i, line in enumerate(lines) if line.startswith("BREAKING CHANGE:")]
    if len(footer_indexes) > 1:
        errors.append(f"{label}: only one BREAKING CHANGE footer is allowed")
    if footer_indexes:
        index = footer_indexes[0]
        if index < 2 or lines[index - 1] != "":
            errors.append(f"{label}: BREAKING CHANGE footer must follow a blank line")
        if not lines[index][len("BREAKING CHANGE:"):].strip():
            errors.append(f"{label}: BREAKING CHANGE footer must be non-empty")
    elif match.group("breaking") and require_breaking_footer:
        errors.append(f"{label}: '!' requires a non-empty BREAKING CHANGE footer")
    return errors


def load_commit_messages(path: Path) -> list[dict[str, Any]]:
    """Load every commit from gh api --paginate --slurp output; fail closed."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not payload:
        raise ValueError("commit API response must contain at least one page")
    commits: list[dict[str, Any]] = []
    for page in payload:
        if not isinstance(page, list):
            raise ValueError("commit API page is not an array")
        commits.extend(page)
    if not commits:
        raise ValueError("commit API response contains no commits")
    for commit in commits:
        if not isinstance(commit, dict) or not isinstance(commit.get("commit"), dict):
            raise ValueError("commit API response contains a malformed commit")
        if not isinstance(commit["commit"].get("message"), str):
            raise ValueError("commit API response is missing a commit message")
        if not isinstance(commit.get("parents"), list):
            raise ValueError("commit API response is missing parent metadata")
    return commits


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--message-file", type=Path)
    parser.add_argument("--pr-title")
    parser.add_argument("--commits-json", type=Path)
    args = parser.parse_args(argv)
    if not any((args.message_file, args.pr_title is not None, args.commits_json)):
        parser.error("provide --message-file, --pr-title, and/or --commits-json")

    errors: list[str] = []
    if args.message_file:
        try:
            errors.extend(validate_message(args.message_file.read_text(encoding="utf-8")))
        except OSError as exc:
            errors.append(f"cannot read message file: {exc}")
    if args.pr_title is not None:
        errors.extend(validate_message(args.pr_title, label="PR title",
                                       require_breaking_footer=False))
    if args.commits_json:
        try:
            commits = load_commit_messages(args.commits_json)
            for commit in commits:
                if len(commit["parents"]) > 1:
                    continue
                sha = str(commit.get("sha", "unknown"))[:12]
                errors.extend(validate_message(
                    commit["commit"]["message"], label=f"commit {sha}"
                ))
            print(f"Audited {len(commits)} PR commits (multi-parent merge commits exempt).")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"cannot prove complete PR commit enumeration: {exc}")

    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("Commit-message policy validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

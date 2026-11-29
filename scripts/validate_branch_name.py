#!/usr/bin/env python3
"""Validate a VoxPipe contributor branch name."""

from __future__ import annotations

import argparse
import re
import sys


BRANCH_NAME_PATTERN = (
    r"^(main|(feat|fix|test|docs|refactor|perf|ci|build|chore|audit|quality)/"
    r"issue-[0-9]+-[a-z0-9]+(-[a-z0-9]+)*)$"
)


def is_valid_branch_name(branch_name: str) -> bool:
    """Return whether *branch_name* follows the repository naming contract."""
    return re.fullmatch(BRANCH_NAME_PATTERN, branch_name) is not None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("branch_name", help="branch name to validate")
    args = parser.parse_args(argv)

    if not is_valid_branch_name(args.branch_name):
        print(
            f"invalid VoxPipe branch name: {args.branch_name!r}; "
            f"expected pattern {BRANCH_NAME_PATTERN}",
            file=sys.stderr,
        )
        return 1

    print(f"valid VoxPipe branch name: {args.branch_name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Fail closed unless required VoxPipe checks pass or scoped work is intentionally skipped."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REQUIRED_JOBS = {
    "changes", "commit-message", "python-tests", "go", "workflow-lint",
    "observability", "postgres-backup-restore", "postgres-pgbackrest-pitr", "telemetry-stack",
    "go-required", "observability-required", "postgres-backup-restore-required",
    "telemetry-stack-required",
}
VALID_RESULTS = {"success", "failure", "cancelled", "skipped"}
SCOPED_AREAS = {
    "python-tests": "python", "go": "go", "workflow-lint": "workflows",
    "observability": "observability", "postgres-backup-restore": "postgres", "postgres-pgbackrest-pitr": "postgres",
    "telemetry-stack": "telemetry",
}


def failed_jobs(needs: dict[str, Any], *, event_name: str) -> list[str]:
    """Return missing, malformed, skipped, or failed required job results."""
    if not isinstance(needs, dict):
        return ["needs payload must be a JSON object"]
    failures: list[str] = []
    missing = REQUIRED_JOBS - needs.keys()
    unexpected = needs.keys() - REQUIRED_JOBS
    failures.extend(f"missing required job result: {name}" for name in sorted(missing))
    failures.extend(f"unexpected job result: {name}" for name in sorted(unexpected))
    changes = needs.get("changes")
    outputs = changes.get("outputs") if isinstance(changes, dict) else None
    if not isinstance(outputs, dict):
        failures.append("changes: missing classifier outputs")
        outputs = {}
    for name in sorted(REQUIRED_JOBS & needs.keys()):
        value = needs[name]
        if not isinstance(value, dict):
            failures.append(f"{name}: result record must be an object")
            continue
        result = value.get("result")
        if not isinstance(result, str) or result not in VALID_RESULTS:
            failures.append(f"{name}: missing or invalid result state {result!r}")
            continue
        if name == "commit-message" and event_name != "pull_request" and result == "skipped":
            continue
        if name in SCOPED_AREAS and result == "skipped":
            area = SCOPED_AREAS[name]
            selected = outputs.get(area)
            if selected == "false":
                continue
            failures.append(f"{name}: skipped although classifier selected {area}={selected!r}")
            continue
        if result != "success":
            failures.append(f"{name}: {result}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--needs-file", required=True, type=Path)
    parser.add_argument("--event", required=True)
    args = parser.parse_args(argv)
    try:
        needs = json.loads(args.needs_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cannot read complete required-job results: {exc}", file=sys.stderr)
        return 1
    failures = failed_jobs(needs, event_name=args.event)
    if failures:
        for failure in failures:
            print(f"ERROR: {failure}", file=sys.stderr)
        return 1
    print(f"All {len(REQUIRED_JOBS)} required job results are acceptable for {args.event}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

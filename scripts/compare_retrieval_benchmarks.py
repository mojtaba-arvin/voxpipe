#!/usr/bin/env python3
"""Compare two aggregate retrieval benchmark runs using deterministic signatures."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .benchmark_retrieval import validate_result
else:
    from benchmark_retrieval import validate_result


def compare_results(first: dict, second: dict) -> dict:
    validate_result(first)
    validate_result(second)
    same_signature = first["stable_signature"] == second["stable_signature"]
    same_commit = first["commit_sha"] == second["commit_sha"]
    same_fixture = first["fixture"]["manifest_sha256"] == second["fixture"]["manifest_sha256"]
    return {
        "schema_version": "1.0.0",
        "benchmark_id": first["benchmark_id"],
        "runs_compared": 2,
        "stable_signatures_match": same_signature,
        "commit_matches": same_commit,
        "fixture_matches": same_fixture,
        "stable_signature": first["stable_signature"] if same_signature else None,
        "performance_metrics_compared": False,
        "performance_comparison_note": (
            "Latency, throughput, index timings and RSS are expected to vary between runs; "
            "only deterministic fixture, configuration, environment and ranking conformance are compared."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    try:
        first = json.loads(args.first.read_text(encoding="utf-8"))
        second = json.loads(args.second.read_text(encoding="utf-8"))
        result = compare_results(first, second)
        encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(encoded, encoding="utf-8")
        else:
            print(encoded, end="")
    except Exception as exc:
        print(f"benchmark comparison failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    return 0 if (
        result["stable_signatures_match"]
        and result["commit_matches"]
        and result["fixture_matches"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())

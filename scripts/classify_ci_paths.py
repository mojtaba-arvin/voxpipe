#!/usr/bin/env python3
"""Classify changed paths into the smallest required VoxPipe CI areas."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Iterable


def classify_validate_paths(paths: Iterable[str]) -> dict[str, bool]:
    flags = {
        "python": False,
        "go": False,
        "observability": False,
        "postgres": False,
        "telemetry": False,
        "workflows": False,
    }
    for path in paths:
        if (
            path.startswith(("src/", "tests/", "eval/", "scripts/", "contracts/openapi/", "benchmarks/retrieval/"))
            or path in {"pyproject.toml", "Makefile"}
            or path.startswith("requirements")
        ):
            flags["python"] = True
        # The Python validation job owns the work-ledger, required-document,
        # repository-skill, and Codex-agent contract checks. Ensure changes to
        # those inputs actually select that job instead of silently skipping it.
        if (
            path in {
                "AGENTS.md",
                "README.md",
                "docs/ROADMAP.md",
                "docs/architecture/overview.md",
                "docs/operations/agent-execution-protocol.md",
                "planning/WORK_ITEMS.json",
                ".codex/config.toml",
                ".github/agent-capabilities.md",
                ".github/agent-gateway.json",
                ".github/agent-gateway-skill.json",
            }
            or path.startswith((".agents/skills/", ".codex/agents/", "docs/architecture/"))
        ):
            flags["python"] = True
        if path.startswith(("cmd/", "internal/", "migrations/", "contracts/openapi/", "sdk/go/")) or path in {"go.mod", "go.sum", "requirements-postgres.txt", "scripts/prepare_test_database.py", "scripts/generate_go_sdk.sh"}:
            flags["go"] = True
        if path.startswith(".github/workflows/"):
            flags["workflows"] = True
        if (
            "telemetry" in path.lower()
            or "observability" in path.lower()
            or path == "requirements-observability.txt"
        ):
            flags["observability"] = True
            flags["telemetry"] = True
        if path.startswith("migrations/") or path in {
            "requirements-postgres.txt",
            "scripts/prepare_test_database.py",
            "scripts/verify_postgres_backup_restore.py",
            "scripts/verify_pgbackrest_pitr.py",
            "scripts/pgbackrest_backup.sh",
            "scripts/pgbackrest_restore.sh",
            "Dockerfile.postgres",
            "compose.backup.yaml",
            "compose.backup.images.yaml",
            "compose.backup.s3.yaml",
            "deploy/backup/pgbackrest.conf",
            "tests/test_pgbackrest_contract.py",
        }:
            flags["postgres"] = True
    return flags


def classify_runtime_paths(paths: Iterable[str]) -> dict[str, bool]:
    flags = {"quickstart": False, "s3": False, "retrieval": False, "images": False}
    for path in paths:
        if (
            path == "requirements-embedding.txt"
            or path == "Dockerfile.retrieval"
            or path == "scripts/verify_retrieval_dependency_runtime.py"
            or path == "tests/test_local_retrieval_embeddings.py"
            or path.startswith("src/voxpipe/retrieval/")
        ):
            flags["retrieval"] = True
        if path in {"Dockerfile.api", "Dockerfile.worker", "Dockerfile.webhook-worker", "Dockerfile.postgres", "scripts/verify_debian_runtime_reproducibility.sh", "scripts/validate_debian_runtime_contracts.py"}:
            flags["images"] = True
        if (
            path.startswith(("src/", "cmd/", "internal/", "contracts/", "migrations/"))
            or path.startswith(("compose", "Dockerfile"))
            or path
            in {
                "scripts/bootstrap_local_postgres.py",
                "scripts/voxpipe_cli.py",
                "scripts/dev_quickstart.py",
                "requirements-dev.txt",
                "requirements-stt.txt",
                "scripts/check_local_stt_runtime.py",
                "requirements-postgres.txt",
                "tests/test_dev_quickstart.py",
            }
        ):
            flags["quickstart"] = True
        if (
            path.startswith(
                (
                    "src/voxpipe/storage/",
                    "src/voxpipe/ingestion/",
                    "internal/storage/",
                    "deploy/s3/",
                    "scripts/verify_s3",
                )
            )
            or path
            in {
                "scripts/prepare_s3_e2e_bucket.py",
                "scripts/prepare_s3_e2e_env.py",
                "scripts/configure_s3_e2e_bucket.py",
                "scripts/validate_s3_lifecycle_policy.py",
                "scripts/reconcile_ingestion.py",
                "requirements-s3.txt",
                "compose.s3-e2e.yaml",
                "tests/test_s3_storage_integration.py",
                "Dockerfile.worker",
            }
            or path in {
                "internal/httpapi/s3_staging.go",
                "internal/httpapi/s3_staging_fault_test.go",
                "internal/httpapi/s3_staging_integration_test.go",
                "internal/httpapi/s3_staging_test.go",
                "internal/httpapi/staging.go",
            }
        ):
            flags["s3"] = True
    return flags


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=("validate", "runtime"))
    parser.add_argument("--paths-file", required=True, type=Path)
    args = parser.parse_args()
    paths = args.paths_file.read_text(encoding="utf-8").splitlines()
    flags = (
        classify_validate_paths(paths)
        if args.workflow == "validate"
        else classify_runtime_paths(paths)
    )
    for name, enabled in flags.items():
        print(f"{name}={str(enabled).lower()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

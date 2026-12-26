#!/usr/bin/env python3
"""Build and operate tenant-scoped immutable transcript index generations."""
from __future__ import annotations

import argparse
import json
import os
import sys

from voxpipe.retrieval.postgres import PostgresSemanticSearchAdapter


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--action",
        required=True,
        choices=("build", "rebuild", "validate", "activate", "rollback", "retire", "erase", "state"),
    )
    parser.add_argument("--tenant", required=True, help="authenticated tenant UUID")
    parser.add_argument("--transcript", help="transcript UUID required for build/rebuild")
    parser.add_argument("--revision", type=int, help="immutable transcript revision; defaults to latest")
    parser.add_argument("--generation", help="generation UUID required for lifecycle actions")
    args = parser.parse_args(argv)

    dsn = os.environ.get("VOXPIPE_RETRIEVAL_DATABASE_DSN", "").strip()
    model = os.environ.get("VOXPIPE_EMBEDDING_MODEL", "").strip()
    model_version = os.environ.get("VOXPIPE_EMBEDDING_MODEL_VERSION", "").strip()
    provider = os.environ.get("VOXPIPE_EMBEDDING_PROVIDER", "local-sentence-transformers").strip()
    if not dsn or not model or not model_version or not provider:
        parser.error("VOXPIPE_RETRIEVAL_DATABASE_DSN, VOXPIPE_EMBEDDING_MODEL and VOXPIPE_EMBEDDING_MODEL_VERSION are required")

    if args.action in {"build", "rebuild"}:
        if not args.transcript:
            parser.error("--transcript is required for build/rebuild")
        if provider != "local-sentence-transformers":
            parser.error("build/rebuild currently requires VOXPIPE_EMBEDDING_PROVIDER=local-sentence-transformers")
        model_path = os.environ.get("VOXPIPE_EMBEDDING_MODEL_PATH", "").strip()
        dimensions = os.environ.get("VOXPIPE_EMBEDDING_DIMENSIONS", "384").strip()
        if not model_path or not os.path.isabs(model_path) or dimensions != "384":
            parser.error("build/rebuild requires an absolute VOXPIPE_EMBEDDING_MODEL_PATH and VOXPIPE_EMBEDDING_DIMENSIONS=384")
        from voxpipe.retrieval.runtime import LocalHybridRetrievalRuntime

        runtime = LocalHybridRetrievalRuntime(
            database_dsn=dsn,
            model_path=model_path,
            model=model,
            model_version=model_version,
            dimensions=384,
            query_prefix=os.environ.get("VOXPIPE_EMBEDDING_QUERY_PREFIX", ""),
            document_prefix=os.environ.get("VOXPIPE_EMBEDDING_DOCUMENT_PREFIX", ""),
        )
        result = runtime.index_transcript(args.tenant, args.transcript, args.revision)
    else:
        if not args.generation:
            parser.error("--generation is required for validate/activate/rollback/retire/erase/state")
        adapter = PostgresSemanticSearchAdapter(dsn, model=model, model_version=model_version, provider=provider)
        operations = {
            "validate": lambda: adapter.validate_generation(args.tenant, args.generation),
            "activate": lambda: adapter.activate_generation(args.tenant, args.generation),
            "rollback": lambda: adapter.rollback_generation(args.tenant, args.generation),
            "retire": lambda: adapter.retire_generation(args.tenant, args.generation),
            "erase": lambda: adapter.erase_generation(args.tenant, args.generation),
            "state": lambda: adapter.generation_state(args.tenant, args.generation),
        }
        result = operations[args.action]()
        if result is None:
            print("generation not found", file=sys.stderr)
            return 2

    print(json.dumps(result, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

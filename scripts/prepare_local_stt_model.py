"""Provision the pinned public local STT model before starting inference."""

from __future__ import annotations

import json
import os

from voxpipe.speech.model_provision import prepare_model


def main() -> int:
    cache_root = os.environ.get("VOXPIPE_STT_MODEL_CACHE", "/models").strip() or "/models"
    manifest = prepare_model(cache_root)
    print(json.dumps({
        "model_id": manifest["model_id"],
        "revision": manifest["revision"],
        "verified_files": len(manifest["files"]),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

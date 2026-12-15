"""Pinned, offline-first provisioning for the local Faster-Whisper model."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Callable, Mapping

MODEL_ID = "Systran/faster-whisper-small"
MODEL_REVISION = "536b0662742c02347bc0e980a01041f333bce120"
MODEL_DIRECTORY = "faster-whisper-small"
MODEL_FILES = {
    "config.json": 2370,
    "model.bin": 483546902,
    "tokenizer.json": 2203239,
    "vocabulary.txt": 459861,
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_model(model_dir: Path, expected_files: Mapping[str, int] = MODEL_FILES) -> dict:
    manifest_path = model_dir / "voxpipe-model-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("local STT model manifest is missing or invalid") from None
    if manifest.get("model_id") != MODEL_ID or manifest.get("revision") != MODEL_REVISION:
        raise ValueError("local STT model identity or pinned revision does not match")
    recorded = manifest.get("files")
    if not isinstance(recorded, dict) or set(recorded) != set(expected_files):
        raise ValueError("local STT model manifest file set does not match")
    for name, expected_size in expected_files.items():
        path = model_dir / name
        entry = recorded.get(name)
        if not path.is_file() or not isinstance(entry, dict):
            raise ValueError(f"local STT model file is missing: {name}")
        if path.stat().st_size != expected_size or entry.get("size") != expected_size:
            raise ValueError(f"local STT model file size does not match: {name}")
        if entry.get("sha256") != _sha256(path):
            raise ValueError(f"local STT model file digest does not match: {name}")
    return manifest


def prepare_model(
    cache_root: str | Path,
    download_snapshot: Callable[..., str] | None = None,
    expected_files: Mapping[str, int] = MODEL_FILES,
) -> dict:
    root = Path(cache_root)
    root.mkdir(parents=True, exist_ok=True)
    target = root / MODEL_DIRECTORY
    if target.exists():
        return verify_model(target, expected_files)

    if download_snapshot is None:
        from huggingface_hub import snapshot_download
        download_snapshot = snapshot_download

    temporary = Path(tempfile.mkdtemp(prefix=".voxpipe-stt-", dir=root))
    try:
        download_snapshot(
            repo_id=MODEL_ID,
            revision=MODEL_REVISION,
            local_dir=str(temporary),
            allow_patterns=list(expected_files),
            token=False,
        )
        shutil.rmtree(temporary / ".cache", ignore_errors=True)
        files = {}
        for name, expected_size in expected_files.items():
            path = temporary / name
            if not path.is_file() or path.stat().st_size != expected_size:
                raise ValueError(f"downloaded STT model file is missing or has an unexpected size: {name}")
            files[name] = {"size": expected_size, "sha256": _sha256(path)}
            path.chmod(0o444)

        manifest = {
            "schema_version": "1.0.0",
            "model_id": MODEL_ID,
            "revision": MODEL_REVISION,
            "files": files,
        }
        manifest_path = temporary / "voxpipe-model-manifest.json"
        manifest_path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
        manifest_path.chmod(0o444)
        os.rename(temporary, target)
        return verify_model(target, expected_files)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise

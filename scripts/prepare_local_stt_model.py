"""Download and verify the pinned public local Faster-Whisper model."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from voxpipe.speech.model_cache import (
    MODEL_DIRECTORY,
    MODEL_REPOSITORY,
    MODEL_REVISION,
    REQUIRED_FILES,
    verify_local_model_directory,
)


def configure_model_cache_environment(root: Path) -> None:
    home = root / ".home"
    hf_home = root / ".hf-home"
    xdg_cache = root / ".cache"
    for directory in (home, hf_home, hf_home / "hub", xdg_cache):
        if directory.is_symlink():
            raise ValueError("model cache environment directories must not be symlinks")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not directory.is_dir():
            raise ValueError("model cache environment path must be a real directory")
    os.environ["HOME"] = str(home)
    os.environ["HF_HOME"] = str(hf_home)
    os.environ["HF_HUB_CACHE"] = str(hf_home / "hub")
    os.environ["XDG_CACHE_HOME"] = str(xdg_cache)
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def prepare_local_model(cache_root: str | Path, downloader=None) -> Path:
    root = Path(cache_root)
    if not root.is_absolute() or root == Path("/") or root.is_symlink():
        raise ValueError("VOXPIPE_STT_MODEL_CACHE must be a non-root real absolute path")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not root.is_dir():
        raise ValueError("model cache root must be a real directory")
    configure_model_cache_environment(root)
    target = root / MODEL_DIRECTORY
    if target.is_symlink():
        raise ValueError("model target must not be a symlink")
    marker = target / ".voxpipe-model-revision"
    if target.is_dir() and marker.is_file():
        if marker.read_text(encoding="utf-8").strip() == MODEL_REVISION and verify_local_model_directory(target):
            return target
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(mode=0o750)
    if downloader is None:
        from huggingface_hub import snapshot_download
        downloader = snapshot_download
    downloader(
        repo_id=MODEL_REPOSITORY,
        revision=MODEL_REVISION,
        repo_type="model",
        local_dir=str(target),
        allow_patterns=list(REQUIRED_FILES),
    )
    if not verify_local_model_directory(target):
        shutil.rmtree(target, ignore_errors=True)
        raise RuntimeError("pinned local STT model download is incomplete or does not match the pinned file sizes")
    marker.write_text(MODEL_REVISION + "\n", encoding="utf-8")
    marker.chmod(0o444)
    return target


def main() -> int:
    cache_root = os.environ.get("VOXPIPE_STT_MODEL_CACHE", "/var/lib/voxpipe/models")
    target = prepare_local_model(cache_root)
    print(f"local STT model ready: {target} revision={MODEL_REVISION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

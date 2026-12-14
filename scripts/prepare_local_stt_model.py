"""Download and verify the pinned public local Faster-Whisper model."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

MODEL_REPOSITORY = "Systran/faster-whisper-tiny"
MODEL_REVISION = "d90ca5fe260221311c53c58e660288d3deb8d356"
MODEL_DIRECTORY = "faster-whisper-tiny"
REQUIRED_FILE_SIZES = {
    "config.json": 2249,
    "model.bin": 75538270,
    "tokenizer.json": 2203239,
    "vocabulary.txt": 459861,
}
REQUIRED_FILES = tuple(REQUIRED_FILE_SIZES)


def prepare_local_model(cache_root: str | Path, downloader=None) -> Path:
    root = Path(cache_root)
    if not root.is_absolute() or root == Path("/"):
        raise ValueError("VOXPIPE_STT_MODEL_CACHE must be a non-root absolute path")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("model cache root must be a real directory")
    target = root / MODEL_DIRECTORY
    if target.is_symlink():
        raise ValueError("model target must not be a symlink")
    marker = target / ".voxpipe-model-revision"
    if target.is_dir() and marker.is_file():
        if marker.read_text(encoding="utf-8").strip() == MODEL_REVISION and _complete(target):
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
    missing = [
        name for name, expected_size in REQUIRED_FILE_SIZES.items()
        if not (target / name).is_file() or (target / name).stat().st_size != expected_size
    ]
    if missing:
        shutil.rmtree(target, ignore_errors=True)
        raise RuntimeError("pinned local STT model download is incomplete: " + ", ".join(missing))
    marker.write_text(MODEL_REVISION + "\n", encoding="utf-8")
    marker.chmod(0o444)
    return target


def _complete(target: Path) -> bool:
    return all(
        (target / name).is_file() and (target / name).stat().st_size == expected_size
        for name, expected_size in REQUIRED_FILE_SIZES.items()
    )


def main() -> int:
    cache_root = os.environ.get("VOXPIPE_STT_MODEL_CACHE", "/var/lib/voxpipe/models")
    target = prepare_local_model(cache_root)
    print(f"local STT model ready: {target} revision={MODEL_REVISION}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Pinned local speech model provenance and cache verification."""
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


def verify_local_model_directory(path: str | Path) -> bool:
    target = Path(path)
    if not target.is_absolute() or target.is_symlink() or not target.is_dir():
        return False
    return all(
        (target / name).is_file()
        and not (target / name).is_symlink()
        and (target / name).stat().st_size == expected_size
        for name, expected_size in REQUIRED_FILE_SIZES.items()
    )

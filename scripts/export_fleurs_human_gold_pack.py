from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import struct
import sys
import wave
import zipfile
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.run_fleurs_lid_benchmark import CONFIGS, REVISION  # noqa: E402

DATASET_ID = "google/fleurs"
CONFIG = "fa_ir"
SPLIT = "test"
LICENSE = "CC-BY-4.0"
ATTRIBUTION = (
    "FLEURS: Few-shot Learning Evaluation of Universal Representations of Speech "
    "(Conneau et al., 2022), Google FLEURS dataset, CC BY 4.0. "
    "https://huggingface.co/datasets/google/fleurs "
    "https://creativecommons.org/licenses/by/4.0/. Audio is redistributed unchanged; VoxPipe adds only pack metadata, blank annotation templates and the guide."
)
GUIDE_PATH = ROOT / "docs" / "evaluation" / "persian-human-gold-annotation-guide.md"
CSV_COLUMNS = ("clip_id", "transcription", "uncertainty", "notes")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _clip_id(source_path: str) -> str:
    material = f"{REVISION}:{CONFIG}:{SPLIT}:voxpipe-human-gold-v1:{source_path}".encode()
    return f"fa-{_sha256(material)[:12]}"


def _audio_metadata(raw: bytes) -> tuple[int, int, int]:
    if len(raw) < 12 or raw[8:12] != b"WAVE" or raw[:4] not in {b"RIFF", b"RIFX", b"RF64"}:
        raise ValueError("FLEURS audio must be a RIFF/RIFX/RF64 WAV file")
    endian = ">" if raw[:4] == b"RIFX" else "<"
    offset = 12
    format_tag = channels = sample_rate = block_align = bits_per_sample = None
    data_size = data_offset = rf64_data_size = None

    while offset + 8 <= len(raw):
        chunk_id = raw[offset:offset + 4]
        chunk_size = struct.unpack(endian + "I", raw[offset + 4:offset + 8])[0]
        chunk_start = offset + 8
        if chunk_id == b"ds64" and chunk_size >= 28:
            rf64_data_size = struct.unpack("<Q", raw[chunk_start + 8:chunk_start + 16])[0]
        elif chunk_id == b"fmt ":
            if chunk_size < 16 or chunk_start + 16 > len(raw):
                raise ValueError("FLEURS WAV has an invalid fmt chunk")
            format_tag, channels, sample_rate, _byte_rate, block_align, bits_per_sample = struct.unpack(
                endian + "HHIIHH", raw[chunk_start:chunk_start + 16]
            )
            if format_tag == 0xFFFE:
                if chunk_size < 40 or chunk_start + 40 > len(raw):
                    raise ValueError("FLEURS extensible WAV fmt chunk is incomplete")
                extension_size = struct.unpack(endian + "H", raw[chunk_start + 16:chunk_start + 18])[0]
                if extension_size < 22:
                    raise ValueError("FLEURS extensible WAV fmt extension is invalid")
                subformat = raw[chunk_start + 24:chunk_start + 40]
                format_tag = struct.unpack("<I", subformat[:4])[0]
            if format_tag not in {1, 3}:
                raise ValueError(f"unsupported FLEURS WAV encoding: {format_tag}")
            if channels < 1 or sample_rate < 1 or block_align < 1 or bits_per_sample < 1:
                raise ValueError("FLEURS WAV metadata contains invalid channel/rate/alignment values")
            if format_tag == 1 and bits_per_sample not in {8, 16, 24, 32}:
                raise ValueError("FLEURS PCM WAV bit depth is unsupported")
            if format_tag == 3 and bits_per_sample not in {32, 64}:
                raise ValueError("FLEURS IEEE-float WAV bit depth is unsupported")
        elif chunk_id == b"data":
            data_offset = chunk_start
            data_size = rf64_data_size if chunk_size == 0xFFFFFFFF and rf64_data_size is not None else chunk_size
            break
        next_offset = chunk_start + chunk_size + (chunk_size & 1)
        if next_offset <= offset:
            raise ValueError("FLEURS WAV contains an invalid chunk length")
        offset = next_offset

    if None in {format_tag, channels, sample_rate, block_align, bits_per_sample, data_size, data_offset}:
        raise ValueError("FLEURS WAV is missing required fmt/data metadata")
    if data_size < block_align or data_size % block_align != 0 or data_offset + data_size > len(raw):
        raise ValueError("FLEURS WAV data chunk is truncated or misaligned")
    frames = data_size // block_align
    if frames < 1:
        raise ValueError("FLEURS WAV must contain non-empty audio")
    return sample_rate, channels, round(frames * 1000 / sample_rate)


def _select_source_paths(dataset: Iterable[dict], sample_count: int, seed: str) -> list[str]:
    paths: list[str] = []
    for row in dataset:
        source_path = row.get("path")
        if not isinstance(source_path, str) or not source_path.strip():
            raise ValueError("FLEURS row is missing its non-empty audio path")
        paths.append(source_path)
    if len(paths) != len(set(paths)):
        raise ValueError("FLEURS source split contains duplicate audio paths")
    if len(paths) < sample_count:
        raise ValueError(f"FLEURS {CONFIG}/{SPLIT} has only {len(paths)} rows; {sample_count} required")
    return sorted(
        paths,
        key=lambda source_path: _sha256(f"{REVISION}:{seed}:{source_path}".encode()),
    )[:sample_count]


def _write_zip_member(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    archive.writestr(info, data)


def _write_zip(
    output_path: Path,
    pack_name: str,
    clips: list[dict],
    audio_by_clip: dict[str, bytes],
    guide: str,
    seed: str,
) -> None:
    manifest = {
        "schema_version": 1,
        "pack_id": pack_name,
        "dataset": {
            "id": DATASET_ID,
            "revision": REVISION,
            "config": CONFIG,
            "split": SPLIT,
            "license": LICENSE,
            "source_parquet_sha256": CONFIGS[CONFIG]["sha256"],
            "attribution": ATTRIBUTION,
        },
        "selection_seed": seed,
        "selection_algorithm": "sha256-sort-v1",
        "sample_count": len(clips),
        "clips": [
            {
                "clip_id": clip["clip_id"],
                "audio_file": clip["audio_file"],
                "audio_sha256": clip["audio_sha256"],
                "sample_rate": clip["sample_rate"],
                "channels": clip["channels"],
                "duration_ms": clip["duration_ms"],
            }
            for clip in clips
        ],
    }
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        _write_zip_member(archive, "manifest.json", (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        _write_zip_member(archive, "ATTRIBUTION.txt", (ATTRIBUTION + "\n").encode("utf-8"))
        _write_zip_member(archive, "ANNOTATION_GUIDE.md", guide.encode("utf-8"))
        template = io.StringIO(newline="")
        writer = csv.writer(template)
        writer.writerow(CSV_COLUMNS)
        for clip in clips:
            writer.writerow((clip["clip_id"], "", "", ""))
        _write_zip_member(archive, "annotations.csv", template.getvalue().encode("utf-8"))
        for clip in clips:
            _write_zip_member(archive, clip["audio_file"], audio_by_clip[clip["clip_id"]])


def export_annotation_packs(
    output_dir: Path,
    *,
    sample_count: int = 50,
    seed: str = "voxpipe-issue-279-v1",
    hub_download: Callable | None = None,
    dataset_loader: Callable | None = None,
    audio_type: Callable | None = None,
    file_hasher: Callable[[Path], str] = _file_sha256,
) -> dict:
    if not isinstance(sample_count, int) or isinstance(sample_count, bool) or sample_count != 50:
        raise ValueError("the human-gold acceptance pack is fixed at exactly 50 clips")
    if not isinstance(seed, str) or not seed.strip():
        raise ValueError("seed must be a non-empty string")
    output_dir = Path(output_dir)
    if output_dir.exists():
        raise FileExistsError(f"refusing to overwrite existing annotation pack directory: {output_dir}")
    if hub_download is None or dataset_loader is None or audio_type is None:
        from datasets import Audio, load_dataset
        from huggingface_hub import hf_hub_download

        hub_download = hub_download or hf_hub_download
        dataset_loader = dataset_loader or load_dataset
        audio_type = audio_type or Audio

    parquet_path = Path(
        hub_download(
            repo_id=DATASET_ID,
            filename=f"{CONFIG}/{SPLIT}-00000-of-00001.parquet",
            repo_type="dataset",
            revision=REVISION,
        )
    )
    actual_parquet_sha = file_hasher(parquet_path)
    expected_parquet_sha = CONFIGS[CONFIG]["sha256"]
    if actual_parquet_sha != expected_parquet_sha:
        raise RuntimeError(
            f"FLEURS parquet SHA-256 mismatch: expected {expected_parquet_sha}, got {actual_parquet_sha}"
        )

    dataset = dataset_loader(
        "parquet",
        data_files={SPLIT: str(parquet_path)},
        split=SPLIT,
        streaming=True,
    )
    dataset = dataset.cast_column("audio", audio_type(decode=False))
    source_paths = _select_source_paths(dataset.select_columns(["path"]), sample_count, seed)
    wanted = set(source_paths)

    audio_by_clip: dict[str, bytes] = {}
    clips: list[dict] = []
    for row in dataset.select_columns(["path", "audio"]):
        source_path = row["path"]
        if source_path not in wanted:
            continue
        audio = row.get("audio")
        raw = audio.get("bytes") if isinstance(audio, dict) else None
        if not raw:
            raise RuntimeError("selected FLEURS audio path has no raw audio bytes")
        clip_id = _clip_id(source_path)
        sample_rate, channels, duration_ms = _audio_metadata(raw)
        audio_file = f"audio/{clip_id}.wav"
        audio_by_clip[clip_id] = raw
        clips.append(
            {
                "clip_id": clip_id,
                "audio_file": audio_file,
                "audio_sha256": _sha256(raw),
                "sample_rate": sample_rate,
                "channels": channels,
                "duration_ms": duration_ms,
            }
        )
    if (
        len(clips) != sample_count
        or len(audio_by_clip) != sample_count
        or len({clip["clip_id"] for clip in clips}) != sample_count
        or set(audio_by_clip) != {_clip_id(item) for item in source_paths}
    ):
        raise RuntimeError(f"selected FLEURS sample mismatch: expected {sample_count}, found {len(clips)}")
    clips.sort(key=lambda item: item["clip_id"])

    guide = GUIDE_PATH.read_text(encoding="utf-8")
    output_dir.mkdir(parents=True, exist_ok=False)
    packs = []
    for pack_name, reverse in (("assignment-a", False), ("assignment-b", True)):
        ordered = list(reversed(clips)) if reverse else list(clips)
        zip_path = output_dir / f"fleurs-fa-ir-{pack_name}.zip"
        _write_zip(zip_path, pack_name, ordered, audio_by_clip, guide, seed)
        packs.append(
            {
                "pack_id": pack_name,
                "file": zip_path.name,
                "sha256": _file_sha256(zip_path),
                "sample_count": sample_count,
            }
        )
    index = {
        "schema_version": 1,
        "dataset_id": DATASET_ID,
        "dataset_revision": REVISION,
        "config": CONFIG,
        "split": SPLIT,
        "source_parquet_sha256": expected_parquet_sha,
        "sample_count": sample_count,
        "seed": seed,
        "selection_algorithm": "sha256-sort-v1",
        "packs": packs,
        "contains_source_transcripts": False,
        "contains_speaker_ids": False,
    }
    (output_dir / "pack-index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-count", type=int, default=50)
    parser.add_argument("--seed", default="voxpipe-issue-279-v1")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path.home() / "voxpipe-human-gold-fleurs-issue279",
    )
    args = parser.parse_args()
    result = export_annotation_packs(args.output_dir, sample_count=args.sample_count, seed=args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

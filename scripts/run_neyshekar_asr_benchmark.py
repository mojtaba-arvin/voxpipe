"""Run a reproducible local CPU ASR benchmark on the complete Neyshekar V6.0 test split."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import io
import json
import platform
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DATASET_ID = "shekar-ai/Neyshekar"
DATASET_REVISION = "30696ada746a66bb3047c984744b5ecfd60fe4e9"
DATASET_LICENSE = "CC0-1.0"
EXPECTED_TEST_ROWS = 2149
EXPECTED_TEST_SPEAKERS = 30
EXPECTED_VALIDATION_ROWS = 1886
EXPECTED_VALIDATION_SPEAKERS = 26
TEST_SHARDS = tuple(
    f"data/test-{index:05d}-of-00004.parquet" for index in range(4)
)
MODEL_ID = "Systran/faster-whisper-small"
MODEL_REVISION = "536b0662742c02347bc0e980a01041f333bce120"
ATTRIBUTION = (
    "Neyshekar: An Open Persian Speech Dataset, Amirivojdan et al., "
    "V6.0, CC0-1.0, https://doi.org/10.5281/zenodo.22223171"
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_split_inventory(
    rows, *, expected_rows: int, expected_speakers: int
) -> tuple[dict, set[str]]:
    """Validate stable IDs and anonymous speaker cardinality without exposing IDs."""
    sample_ids: set[str] = set()
    speaker_ids: set[str] = set()
    count = 0
    for row in rows:
        sample_id = str(row.get("id", "")).strip()
        speaker_id = str(row.get("speaker_id", "")).strip()
        if not sample_id or not speaker_id:
            raise RuntimeError("dataset row is missing its sample or speaker identifier")
        if sample_id in sample_ids:
            raise RuntimeError("dataset split contains duplicate sample identifiers")
        sample_ids.add(sample_id)
        speaker_ids.add(speaker_id)
        count += 1
    if count != expected_rows:
        raise RuntimeError(
            f"dataset split row count mismatch: expected {expected_rows}, found {count}"
        )
    if len(speaker_ids) != expected_speakers:
        raise RuntimeError(
            "dataset split speaker count mismatch: "
            f"expected {expected_speakers}, found {len(speaker_ids)}"
        )
    return {"rows": count, "speakers": len(speaker_ids)}, speaker_ids


def build_split_fingerprint(rows) -> str:
    """Hash ordered sample/audio/reference digests; never include transcript or speaker IDs."""
    digest = hashlib.sha256()
    normalized = sorted(rows, key=lambda row: row["sample_id"])
    for row in normalized:
        value = {
            "sample_id": row["sample_id"],
            "audio_sha256": row["audio_sha256"],
            "reference_sha256": row["reference_sha256"],
            "duration_ms": row["duration_ms"],
        }
        digest.update(
            json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()


def decode_audio(raw_audio, declared_duration, *, soundfile, numpy):
    """Decode and validate one audio payload without writing it to disk."""
    if not isinstance(raw_audio, bytes) or not raw_audio:
        raise RuntimeError("test row does not expose immutable audio bytes")
    try:
        waveform, sample_rate = soundfile.read(
            io.BytesIO(raw_audio), dtype="float32", always_2d=False
        )
    except Exception:
        raise RuntimeError("test audio cannot be decoded") from None
    waveform = numpy.asarray(waveform, dtype=numpy.float32)
    if sample_rate != 16000 or waveform.ndim != 1 or waveform.size == 0:
        raise RuntimeError("test audio is not non-empty mono 16 kHz audio")
    duration_ms = round(waveform.size * 1000 / sample_rate)
    if abs(duration_ms - round(float(declared_duration) * 1000)) > 100:
        raise RuntimeError("audio duration does not match dataset metadata")
    return waveform, duration_ms


def validate_speaker_disjointness(validation_speakers, test_speakers) -> None:
    if validation_speakers.intersection(test_speakers):
        raise RuntimeError("validation and test splits contain overlapping speaker IDs")


def _load_split(load_dataset, Audio, split: str):
    dataset = load_dataset(
        DATASET_ID,
        split=split,
        streaming=True,
        revision=DATASET_REVISION,
    )
    return dataset.cast_column("audio", Audio(decode=False))


def run(output_dir: Path) -> dict:
    import numpy as np
    import soundfile as sf
    from datasets import Audio, load_dataset
    from faster_whisper import WhisperModel
    from huggingface_hub import hf_hub_download, snapshot_download

    from benchmark_stt import score

    shard_hashes = {
        filename: sha256_file(
            Path(
                hf_hub_download(
                    repo_id=DATASET_ID,
                    filename=filename,
                    repo_type="dataset",
                    revision=DATASET_REVISION,
                )
            )
        )
        for filename in TEST_SHARDS
    }

    validation_rows = [
        {"id": row.get("id"), "speaker_id": row.get("speaker_id")}
        for row in _load_split(load_dataset, Audio, "validation")
    ]
    validation_summary, validation_speakers = validate_split_inventory(
        validation_rows,
        expected_rows=EXPECTED_VALIDATION_ROWS,
        expected_speakers=EXPECTED_VALIDATION_SPEAKERS,
    )

    model_dir = Path(
        snapshot_download(repo_id=MODEL_ID, revision=MODEL_REVISION)
    )
    model_hash = sha256_file(model_dir / "model.bin")
    model = WhisperModel(
        str(model_dir),
        device="cpu",
        compute_type="int8",
        local_files_only=True,
    )

    scoring_rows: list[dict] = []
    inventory_rows: list[dict] = []
    fingerprint_rows: list[dict] = []
    total_audio_seconds = 0.0
    seen_test_sample_ids: set[str] = set()

    for row in _load_split(load_dataset, Audio, "test"):
        sample_id = str(row.get("id", "")).strip()
        speaker_id = str(row.get("speaker_id", "")).strip()
        reference = row.get("text")
        declared_duration = row.get("duration")
        audio = row.get("audio") or {}
        raw_audio = audio.get("bytes")

        if not sample_id or not speaker_id:
            raise RuntimeError("test row is missing its sample or speaker identifier")
        if sample_id in seen_test_sample_ids:
            raise RuntimeError("test split contains duplicate sample identifiers")
        if len(seen_test_sample_ids) >= EXPECTED_TEST_ROWS:
            raise RuntimeError("test split contains more rows than the pinned inventory")
        seen_test_sample_ids.add(sample_id)
        if not isinstance(reference, str) or not reference.strip():
            raise RuntimeError("test row has an empty or invalid reference")
        if not isinstance(declared_duration, (int, float)) or declared_duration <= 0:
            raise RuntimeError("test row has invalid duration metadata")
        waveform, duration_ms = decode_audio(
            raw_audio, declared_duration, soundfile=sf, numpy=np
        )

        audio_sha256 = hashlib.sha256(raw_audio).hexdigest()
        reference_sha256 = hashlib.sha256(reference.encode("utf-8")).hexdigest()
        started = time.perf_counter()
        segments, _ = model.transcribe(
            waveform,
            language="fa",
            beam_size=5,
            word_timestamps=False,
            vad_filter=True,
        )
        hypothesis = " ".join(
            segment.text.strip() for segment in segments if segment.text.strip()
        ).strip()
        inference_seconds = max(0.0, time.perf_counter() - started)
        audio_seconds = duration_ms / 1000

        scoring_rows.append(
            {
                "reference": reference,
                "hypothesis": hypothesis,
                "audio_duration_seconds": audio_seconds,
                "inference_seconds": inference_seconds,
            }
        )
        inventory_rows.append({"id": sample_id, "speaker_id": speaker_id})
        fingerprint_rows.append(
            {
                "sample_id": sample_id,
                "audio_sha256": audio_sha256,
                "reference_sha256": reference_sha256,
                "duration_ms": duration_ms,
            }
        )
        total_audio_seconds += audio_seconds

    test_summary, test_speakers = validate_split_inventory(
        inventory_rows,
        expected_rows=EXPECTED_TEST_ROWS,
        expected_speakers=EXPECTED_TEST_SPEAKERS,
    )
    validate_speaker_disjointness(validation_speakers, test_speakers)

    metrics = score(scoring_rows)
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = {
        "schema_version": 1,
        "dataset": {
            "id": DATASET_ID,
            "revision": DATASET_REVISION,
            "license": DATASET_LICENSE,
            "attribution": ATTRIBUTION,
            "test_split": {
                **test_summary,
                "audio_seconds": round(total_audio_seconds, 3),
                "split_fingerprint_sha256": build_split_fingerprint(fingerprint_rows),
                "source_shard_sha256": shard_hashes,
            },
            "validation_split": validation_summary,
            "validation_test_speaker_overlap": 0,
            "train_split_downloaded": False,
            "train_split_boundary": (
                "The upstream V6.0 dataset card states that splits are speaker-disjoint. "
                "The train split was not downloaded; this run independently verifies "
                "validation/test speaker separation only."
            ),
        },
        "model": {
            "id": MODEL_ID,
            "revision": MODEL_REVISION,
            "model_bin_sha256": model_hash,
            "license": "MIT",
            "device": "cpu",
            "compute_type": "int8",
            "beam_size": 5,
            "vad_filter": True,
        },
        "metrics": metrics,
        "execution": {
            "completed_samples": len(scoring_rows),
            "failed_samples": 0,
            "rejected_samples": 0,
        },
        "environment": {
            "python": sys.version,
            "platform": platform.platform(),
            "processor": platform.processor(),
            "dependencies": {
                name: importlib.metadata.version(name)
                for name in (
                    "datasets",
                    "faster-whisper",
                    "huggingface-hub",
                    "numpy",
                    "soundfile",
                )
            },
        },
        "limitations": [
            "This is a public read-speech test split, not natural conversation.",
            "No human-gold adjudication or production-quality claim is made.",
            "No speaker identification is attempted; speaker identifiers are not emitted.",
            "The train split is not downloaded; train/test disjointness relies on the upstream V6.0 split contract.",
            "Audio, references, hypotheses, and per-item results are not written to the output or CI artifacts.",
            "Hosted inference and remote audio egress are not used.",
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("benchmark-results/neyshekar-v6-asr"),
    )
    args = parser.parse_args()
    print(json.dumps(run(args.output_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

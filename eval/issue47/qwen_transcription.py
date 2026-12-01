"""Bounded Qwen3-ASR Persian evaluation over a publisher-provided full archive.

Audio, reference sentences and hypotheses are temporary. Only aggregate metrics,
failure counts and pinned model/dataset provenance are written to the report.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import platform
import resource
import secrets
import shutil
import tarfile
import tempfile
import time
import unicodedata
from contextlib import nullcontext
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
DATASET_ID = "cmu5xazgy00finq074vaqo1b3"
DATASET_VERSION = "cv-corpus-27.0-2026-09-11"
MODEL_ID = "Qwen/Qwen3-ASR-0.6B-hf"
MODEL_REVISION = "40946090cac63fc01d723a83174e16515073d7c0"
MODEL_LICENSE = "Apache-2.0"
LID_MODEL_ID = "speechbrain/lang-id-voxlingua107-ecapa"
LID_MODEL_REVISION = "0253049ae131d6a4be1c4f0d8b0ff483a0f8c8e9"
LID_MODEL_LICENSE = "Apache-2.0"
LID_CONFIDENCE_THRESHOLD = 0.5
FORCED_LANGUAGE = "Persian"
MAX_NEW_TOKENS = 256
DO_SAMPLE = False
BATCH_SIZE = 1
LID_SAMPLE_RATE = 16000
DEFAULT_OUTPUT = ROOT / "eval" / "artifacts" / "issue47" / "qwen3_asr_persian.json"
OUTPUT_SCHEMA = ROOT / "eval" / "issue47" / "qwen3_asr_persian.schema.json"
MAX_ARCHIVE_BYTES = 12 * 1024 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 128 * 1024 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 500_000
MAX_AUDIO_FILE_BYTES = 32 * 1024 * 1024
MAX_CLIPS = 50
MIN_AUDIO_DURATION_SECONDS = 1.0
CANDIDATE_SCAN_LIMIT = 100
REFERENCE_LENGTH_BUCKET_KEYS = ("1-5", "6-10", "11-20", "21+")
LID_CONFIDENCE_BAND_KEYS = ("0.50-0.60", "0.60-0.70", "0.70-0.80", "0.80-0.90", "0.90-1.00")


def _reference_length_bucket(word_count: int) -> str:
    if word_count <= 5:
        return "1-5"
    if word_count <= 10:
        return "6-10"
    if word_count <= 20:
        return "11-20"
    return "21+"


def _lid_confidence_band(confidence: float) -> str:
    if not math.isfinite(confidence) or not 0.5 <= confidence <= 1.0:
        raise ValueError("selected Persian LID confidence must be finite and between 0.5 and 1.0")
    if confidence < 0.6:
        return "0.50-0.60"
    if confidence < 0.7:
        return "0.60-0.70"
    if confidence < 0.8:
        return "0.70-0.80"
    if confidence < 0.9:
        return "0.80-0.90"
    return "0.90-1.00"
AUDIO_SUFFIXES = {".mp3", ".wav", ".ogg", ".flac", ".m4a"}
_TRANSLATION = str.maketrans({
    "ي": "ی", "ى": "ی", "ك": "ک", "ۀ": "ه",
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
    "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
    "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
})


def normalize_text(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).translate(_TRANSLATION)
    chars = []
    for char in value:
        category = unicodedata.category(char)
        if category.startswith("P") or category.startswith("S") or category == "Mn":
            chars.append(" ")
        else:
            chars.append(char)
    return " ".join("".join(chars).split())


def edit_distance(reference: list[str], hypothesis: list[str]) -> int:
    if len(reference) < len(hypothesis):
        reference, hypothesis = hypothesis, reference
    previous = list(range(len(hypothesis) + 1))
    for i, ref_token in enumerate(reference, 1):
        current = [i]
        for j, hyp_token in enumerate(hypothesis, 1):
            current.append(min(
                current[-1] + 1,
                previous[j] + 1,
                previous[j - 1] + (ref_token != hyp_token),
            ))
        previous = current
    return previous[-1]


def edit_operation_counts(reference: list[str], hypothesis: list[str]) -> dict[str, int]:
    """Return directional Levenshtein operation counts without retaining text.

    Ties are resolved deterministically: match, substitution, deletion, insertion.
    The counts are aggregate diagnostics, not semantic error-cause attribution.
    """
    rows, columns = len(reference), len(hypothesis)
    costs = [[0] * (columns + 1) for _ in range(rows + 1)]
    for i in range(1, rows + 1):
        costs[i][0] = i
    for j in range(1, columns + 1):
        costs[0][j] = j
    for i in range(1, rows + 1):
        for j in range(1, columns + 1):
            substitution_cost = 0 if reference[i - 1] == hypothesis[j - 1] else 1
            costs[i][j] = min(
                costs[i - 1][j] + 1,
                costs[i][j - 1] + 1,
                costs[i - 1][j - 1] + substitution_cost,
            )

    counts = {"insertions": 0, "deletions": 0, "substitutions": 0}
    i, j = rows, columns
    while i or j:
        if i and j and reference[i - 1] == hypothesis[j - 1] and costs[i][j] == costs[i - 1][j - 1]:
            i -= 1
            j -= 1
        elif i and j and costs[i][j] == costs[i - 1][j - 1] + 1:
            counts["substitutions"] += 1
            i -= 1
            j -= 1
        elif i and costs[i][j] == costs[i - 1][j] + 1:
            counts["deletions"] += 1
            i -= 1
        elif j and costs[i][j] == costs[i][j - 1] + 1:
            counts["insertions"] += 1
            j -= 1
        else:
            raise RuntimeError("unable to reconstruct edit operations")
    if sum(counts.values()) != costs[rows][columns]:
        raise RuntimeError("edit operation counts do not equal Levenshtein distance")
    return counts


def corpus_error_rates(references: list[str], hypotheses: list[str]) -> dict[str, Any]:
    if not references or len(references) != len(hypotheses):
        raise ValueError("references and hypotheses must be non-empty and have equal length")
    word_errors = char_errors = reference_words = reference_chars = 0
    operation_totals = {
        f"{level}_{operation}": 0
        for level in ("word", "character")
        for operation in ("insertions", "deletions", "substitutions")
    }
    for reference, hypothesis in zip(references, hypotheses, strict=True):
        ref = normalize_text(reference)
        hyp = normalize_text(hypothesis)
        ref_words, hyp_words = ref.split(), hyp.split()
        if not ref_words or not ref:
            raise ValueError("reference sentences must contain non-whitespace text")
        word_ops = edit_operation_counts(ref_words, hyp_words)
        character_ops = edit_operation_counts(list(ref.replace(" ", "")), list(hyp.replace(" ", "")))
        word_errors += sum(word_ops.values())
        char_errors += sum(character_ops.values())
        for operation, count in word_ops.items():
            operation_totals[f"word_{operation}"] += count
        for operation, count in character_ops.items():
            operation_totals[f"character_{operation}"] += count
        reference_words += len(ref_words)
        reference_chars += len(ref.replace(" ", ""))
    return {
        "word_errors": word_errors,
        "character_errors": char_errors,
        **operation_totals,
        "reference_words": reference_words,
        "reference_characters": reference_chars,
        "wer": round(word_errors / reference_words, 6),
        "cer": round(char_errors / reference_chars, 6),
    }


def _read_archive_records(archive: tarfile.TarFile) -> tuple[dict[str, tarfile.TarInfo], list[tuple[tarfile.TarInfo, str]]]:
    members = archive.getmembers()
    if len(members) > MAX_ARCHIVE_MEMBERS:
        raise ValueError("Common Voice archive exceeds the 500,000-member safety limit")
    total_size = 0
    audio_by_basename: dict[str, tarfile.TarInfo] = {}
    metadata_members = []
    for member in members:
        if member.issym() or member.islnk() or member.isdev():
            raise ValueError("sample archive contains unsupported link or device entries")
        if not member.isfile():
            continue
        total_size += member.size
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("Common Voice archive exceeds the 128 GiB uncompressed safety limit")
        basename = PurePosixPath(member.name).name
        suffix = PurePosixPath(basename).suffix.lower()
        if suffix in AUDIO_SUFFIXES:
            if basename in audio_by_basename:
                raise ValueError("sample archive contains ambiguous duplicate audio basenames")
            if member.size <= 0 or member.size > MAX_AUDIO_FILE_BYTES:
                raise ValueError("sample audio file is empty or exceeds the 32 MiB safety limit")
            audio_by_basename[basename] = member
        elif suffix == ".tsv" and PurePosixPath(member.name).name in {"validated.tsv", "train.tsv", "sample.tsv"}:
            metadata_members.append(member)
    if not metadata_members:
        raise ValueError("sample archive contains no supported Common Voice TSV metadata")
    metadata_members.sort(key=lambda member: {
        "validated.tsv": 0, "sample.tsv": 1, "train.tsv": 2
    }.get(PurePosixPath(member.name).name, 3))
    return audio_by_basename, [(member, "") for member in metadata_members]


def _load_reference_rows(archive: tarfile.TarFile, metadata_member: tarfile.TarInfo,
                         audio_by_basename: dict[str, tarfile.TarInfo],
                         candidate_limit: int = CANDIDATE_SCAN_LIMIT) -> list[tuple[tarfile.TarInfo, str]]:
    if not 1 <= candidate_limit <= 100:
        raise ValueError("candidate scan limit must be between 1 and 100")
    stream = archive.extractfile(metadata_member)
    if stream is None:
        raise ValueError("unable to read Common Voice metadata member")
    rows: list[tuple[tarfile.TarInfo, str]] = []
    with io.TextIOWrapper(stream, encoding="utf-8", newline="") as text_stream:
        reader = csv.reader(text_stream, delimiter="\t")
        try:
            header = next(reader)
        except StopIteration as exc:
            raise ValueError("Common Voice TSV is empty") from exc
        try:
            path_index = header.index("path")
            sentence_index = header.index("sentence")
        except ValueError as exc:
            raise ValueError("Common Voice TSV must contain path and sentence columns") from exc
        for row in reader:
            if max(path_index, sentence_index) >= len(row):
                continue
            audio_name = PurePosixPath(row[path_index]).name
            sentence = row[sentence_index].strip()
            member = audio_by_basename.get(audio_name)
            if member is None or not sentence:
                continue
            rows.append((member, sentence))
            if len(rows) >= candidate_limit:
                break
    return rows



def build_report(*, metrics: dict[str, Any] | None, manifest_id: str, manifest_sha256: str | None, sample_count: int, requested_sample_count: int,
                 selected_sample_count: int, selection_shortfall_count: int,
                 candidate_scan_limit: int, candidate_rows_scanned: int,
                 duration_rejected_count: int, duration_probe_failures: int,
                 audio_seconds: float, inference_seconds: float, peak_rss_bytes: int,
                 torch_version: str, transformers_version: str,
                 speechbrain_version: str, torchaudio_version: str, huggingface_hub_version: str,
                 language_id_failures: dict[str, int],
                 language_id_predicted_label_counts: dict[str, int] | None = None,
                 transcription_failures: dict[str, int],
                 reference_length_buckets: dict[str, int],
                 language_id_confidence_bands: dict[str, int],
                 language_id_confidence_threshold: float = LID_CONFIDENCE_THRESHOLD,
                 compute_type: str = "float32") -> dict[str, Any]:
    if not 0 <= sample_count <= MAX_CLIPS or not 1 <= requested_sample_count <= MAX_CLIPS:
        raise ValueError("sample counts must remain within the 50-clip experiment bound")
    if not 0 <= selected_sample_count <= requested_sample_count:
        raise ValueError("selected sample count must remain within the requested sample bound")
    if selected_sample_count + selection_shortfall_count != requested_sample_count:
        raise ValueError("LID-accepted clips and selection shortfall must account for the requested sample")
    if sample_count + sum(transcription_failures.values()) != selected_sample_count:
        raise ValueError("accepted hypotheses and transcription failures must account for LID-accepted clips")
    for label, counts in (
        ("reference length buckets", reference_length_buckets),
        ("language-ID confidence bands", language_id_confidence_bands),
    ):
        expected_keys = REFERENCE_LENGTH_BUCKET_KEYS if label == "reference length buckets" else LID_CONFIDENCE_BAND_KEYS
        if (
            not isinstance(counts, dict)
            or set(counts) != set(expected_keys)
            or any(isinstance(value, bool) or not isinstance(value, int) or value < 0 for value in counts.values())
            or sum(counts.values()) != selected_sample_count
        ):
            raise ValueError(f"{label} must be bounded aggregate counts for every LID-accepted selected clip")
    predicted_label_counts = language_id_predicted_label_counts or {}
    if (
        not isinstance(predicted_label_counts, dict)
        or len(predicted_label_counts) > 107
        or any(
            not isinstance(label, str) or not 1 <= len(label) <= 32
            or not label.isascii() or not label.replace("_", "").replace("-", "").isalnum()
            or label != label.lower()
            or isinstance(count, bool) or not isinstance(count, int) or count < 0
            for label, count in predicted_label_counts.items()
        )
        or sum(predicted_label_counts.values()) != candidate_rows_scanned - duration_rejected_count - duration_probe_failures - language_id_failures.get("classification_error", 0)
    ):
        raise ValueError("predicted language labels must be bounded aggregate counts for every successful classification")
    if (
        not 1 <= candidate_scan_limit <= 100
        or not 0 <= candidate_rows_scanned <= candidate_scan_limit
        or not 0 <= duration_rejected_count <= candidate_rows_scanned
        or not 0 <= duration_probe_failures <= candidate_rows_scanned
        or duration_rejected_count + duration_probe_failures > candidate_rows_scanned
    ):
        raise ValueError("candidate selection counts are invalid")
    if audio_seconds < 0 or inference_seconds < 0 or peak_rss_bytes <= 0:
        raise ValueError("audio duration, inference duration and peak RSS must be valid")
    if (not math.isfinite(language_id_confidence_threshold)
            or not LID_CONFIDENCE_THRESHOLD <= language_id_confidence_threshold <= 1.0):
        raise ValueError("language-ID confidence threshold must be finite and at least 0.5 and at most 1")
    status = "passed" if sample_count == requested_sample_count and selected_sample_count == requested_sample_count and selection_shortfall_count == 0 else "failed"
    if status == "passed" and metrics is None:
        raise ValueError("a complete Persian sample requires aggregate metrics")
    result = {
        "schema_version": 1,
        "status": status,
        "manifest_id": manifest_id,
        "manifest_sha256": manifest_sha256,
        "dataset_id": DATASET_ID,
        "dataset_version": DATASET_VERSION,
        "source_kind": "scripted_read_speech",
        "locale": "fa",
        "task": "ASR",
        "license": "CC0-1.0",
        "model_id": MODEL_ID,
        "model_revision": MODEL_REVISION,
        "model_license": MODEL_LICENSE,
        "language_id_model_id": LID_MODEL_ID,
        "language_id_model_revision": LID_MODEL_REVISION,
        "language_id_model_license": LID_MODEL_LICENSE,
        "language_id_confidence_threshold": language_id_confidence_threshold,
        "language_id_supported_languages": ["ar", "fa"],
        "language_id_threshold_calibration": {
            "dataset_id": "google/fleurs",
            "dataset_revision": "6989e5bd2dc37546a93ae5d857bc04325e6a3738",
            "dataset_license": "CC-BY-4.0",
            "validation_run_id": 46145923356,
            "min_selective_accuracy": 0.99,
            "min_coverage": 0.50,
            "minimum_confidence_floor": 0.50,
            "selected_threshold": 0.50,
        },
        "language_id_threshold_policy": "validation_calibrated_minimum_confidence_floor_0_5_top_label_fa_with_zero_and_tie_abstention",
        "language_id_held_out_control": {
            "dataset_id": "google/fleurs",
            "dataset_revision": "6989e5bd2dc37546a93ae5d857bc04325e6a3738",
            "dataset_license": "CC-BY-4.0",
            "test_run_id": 46145923356,
            "test_head_sha": "7d102ed672a40e90ea29738d45a78cb220335f74",
            "sample_count": 400,
            "accuracy": 0.9225,
            "macro_f1": 0.763700857227313,
            "coverage": 0.9225,
            "selective_accuracy": 1.0,
            "abstention_rate": 0.0775,
            "persian_samples": 100,
            "persian_correct": 100,
            "arabic_samples": 100,
            "arabic_correct": 99,
            "persian_arabic_cross_confusions": 0,
            "negative_control_languages": ["en", "de"],
            "negative_control_false_accepts": 0,
            "negative_control_abstentions": 30,
        },
        "language_id_failures": language_id_failures,
        "language_id_predicted_label_counts": predicted_label_counts,
        "reference_length_buckets": reference_length_buckets,
        "language_id_confidence_bands": language_id_confidence_bands,
        "transcription_failures": transcription_failures,
        "language_strategy": "independent_voxlingua107_gate_then_forced_persian",
        "forced_language": FORCED_LANGUAGE,
        "max_new_tokens": MAX_NEW_TOKENS,
        "do_sample": DO_SAMPLE,
        "batch_size": BATCH_SIZE,
        "language_id_sample_rate": LID_SAMPLE_RATE,
        "device": "cpu",
        "compute_type": compute_type,
        "sample_count": sample_count,
        "requested_sample_count": requested_sample_count,
        "selected_sample_count": selected_sample_count,
        "selection_shortfall_count": selection_shortfall_count,
        "candidate_scan_limit": candidate_scan_limit,
        "candidate_rows_scanned": candidate_rows_scanned,
        "duration_rejected_count": duration_rejected_count,
        "duration_probe_failures": duration_probe_failures,
        "selection_policy": "first_requested_lid_accepted_fa_within_bounded_duration_validated_tsv_candidate_scan",
        "min_audio_duration_seconds": MIN_AUDIO_DURATION_SECONDS,
        "rejected_sample_count": requested_sample_count - sample_count,
        "audio_duration_seconds": round(audio_seconds, 4),
        "inference_seconds": round(inference_seconds, 6),
        "real_time_factor": round(inference_seconds / audio_seconds, 6) if audio_seconds > 0 else None,
        "word_errors": metrics["word_errors"] if metrics is not None else None,
        "character_errors": metrics["character_errors"] if metrics is not None else None,
        "word_insertions": metrics["word_insertions"] if metrics is not None else None,
        "word_deletions": metrics["word_deletions"] if metrics is not None else None,
        "word_substitutions": metrics["word_substitutions"] if metrics is not None else None,
        "character_insertions": metrics["character_insertions"] if metrics is not None else None,
        "character_deletions": metrics["character_deletions"] if metrics is not None else None,
        "character_substitutions": metrics["character_substitutions"] if metrics is not None else None,
        "reference_words": metrics["reference_words"] if metrics is not None else None,
        "reference_characters": metrics["reference_characters"] if metrics is not None else None,
        "wer": metrics["wer"] if metrics is not None else None,
        "cer": metrics["cer"] if metrics is not None else None,
        "peak_rss_bytes": peak_rss_bytes,
        "torch_version": torch_version,
        "transformers_version": transformers_version,
        "speechbrain_version": speechbrain_version,
        "torchaudio_version": torchaudio_version,
        "huggingface_hub_version": huggingface_hub_version,
        "python_version": platform.python_version(),
        "transcript_text_uploaded": False,
        "audio_uploaded": False,
        "speaker_ids_used": False,
        "warnings": [
            "Common Voice is scripted read-speech, not natural conversation.",
            "WER/CER describe only this bounded 50-clip evaluation from the full publisher archive and are not human-gold or production-quality evidence.",
            "Audio, reference sentences and model hypotheses are temporary; only aggregate metrics and pinned provenance are reported.",
            "Inference time and real-time factor include independent language identification plus Qwen decoding, but exclude model initialization and archive download.",
            "Selection deterministically scans up to candidate_scan_limit matching validated.tsv rows, rejects clips failing the minimum one-second probed and decoded duration or independent Persian LID gate, and freezes the first requested LID-accepted clips; this model-filtered sample is not a representative random sample, and no clip is replaced after Qwen transcription failure.",
            "The temporary alignment manifest contains only the same accepted audio paths and Qwen hypotheses; it is deleted after WhisperX runs and is never uploaded.",
            "An independent pinned VoxLingua107 audio-language gate must classify Persian as the top label in the explicit fa/ar inventory before Qwen inference.",
            "The FLEURS-calibrated confidence threshold is a positive 0.5 minimum floor; zero and tied top scores abstain and cannot pass the independent Persian gate.",
            "Qwen is conditioned with language=Persian only after the independent language gate; language forcing is not treated as evidence that the audio itself is Persian.",
            "Arabic and other/undetermined language-gate failures, plus empty transcription outputs, are counted separately.",
            "Reference-length buckets and confidence bands are aggregate counts for the frozen LID-accepted sample only; no per-clip values are retained.",
            "If the bounded candidate scan cannot fill the requested sample with LID-accepted clips, or any frozen-sample hypothesis is empty, the experiment fails and WER/CER remain null; rejected preselection candidates are counted separately.",
            "Qwen3-ForcedAligner does not list Persian; this ASR report contains no timestamps or alignment claims.",
        ],
    }
    schema = json.loads(OUTPUT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(result)
    return result


def run_evaluation(archive_path: Path, output_path: Path, cache_dir: Path,
                   max_clips: int = MAX_CLIPS, model: Any | None = None,
                   processor: Any | None = None,
                   model_loader: Callable[[Path], Any] | None = None,
                   language_identifier: Any | None = None,
                   language_identifier_loader: Callable[[Path], Any] | None = None,
                   language_id_confidence_threshold: float = LID_CONFIDENCE_THRESHOLD,
                   intermediate_dir: Path | None = None,
                   candidate_scan_limit: int = CANDIDATE_SCAN_LIMIT) -> dict[str, Any]:
    if not archive_path.is_file() or archive_path.stat().st_size <= 0:
        raise ValueError("Common Voice archive must be an existing non-empty file")
    if archive_path.stat().st_size > MAX_ARCHIVE_BYTES:
        raise ValueError("Common Voice archive exceeds the 12 GiB safety limit")
    if not 1 <= max_clips <= MAX_CLIPS:
        raise ValueError(f"max_clips must be between 1 and {MAX_CLIPS}")
    if not 1 <= candidate_scan_limit <= 100:
        raise ValueError("candidate scan limit must be between 1 and 100")
    if (not math.isfinite(language_id_confidence_threshold)
            or not LID_CONFIDENCE_THRESHOLD <= language_id_confidence_threshold <= 1.0):
        raise ValueError("language-ID confidence threshold must be finite and at least 0.5 and at most 1")

    if intermediate_dir is not None:
        intermediate_dir = intermediate_dir.resolve()
        intermediate_dir.mkdir(parents=True, exist_ok=True)
        if any(intermediate_dir.iterdir()):
            raise ValueError("alignment intermediate directory must be empty")
        temporary_context = nullcontext(str(intermediate_dir))
    else:
        temporary_context = tempfile.TemporaryDirectory(prefix="voxpipe-qwen-persian-")
    alignment_rows: list[dict[str, str]] = []
    manifest_id = secrets.token_hex(32)
    manifest_sha256: str | None = None
    with temporary_context as temporary:
        temp_root = Path(temporary)
        references: list[str] = []
        hypotheses: list[str] = []
        audio_seconds = 0.0
        inference_seconds = 0.0
        language_id_failures = {"arabic": 0, "low_confidence": 0, "out_of_inventory": 0, "classification_error": 0, "other_or_undetermined": 0}
        language_id_predicted_label_counts: dict[str, int] = {}
        transcription_failures = {"empty_output": 0, "unexpected_language": 0, "inference_error": 0}
        duration_rejected_count = 0
        duration_probe_failures = 0
        candidate_rows_scanned = 0
        selected: list[tuple[str, Path, float, float]] = []
        with tarfile.open(archive_path, mode="r:gz") as archive:
            audio_by_basename, metadata_members = _read_archive_records(archive)
            candidates = _load_reference_rows(
                archive, metadata_members[0][0], audio_by_basename, candidate_scan_limit
            )
            for candidate_index, (member, reference) in enumerate(candidates, start=1):
                candidate_rows_scanned += 1
                audio_path = temp_root / (
                    f"candidate-{candidate_index:04d}{PurePosixPath(member.name).suffix.lower()}"
                )
                extracted = archive.extractfile(member)
                if extracted is None:
                    duration_probe_failures += 1
                    continue
                try:
                    with extracted, audio_path.open("wb") as output:
                        shutil.copyfileobj(extracted, output, length=1024 * 1024)
                    duration = min(
                        _audio_duration_seconds(audio_path),
                        _decoded_audio_duration_seconds(audio_path),
                    )
                except Exception:
                    duration_probe_failures += 1
                    audio_path.unlink(missing_ok=True)
                    continue
                if duration < MIN_AUDIO_DURATION_SECONDS:
                    duration_rejected_count += 1
                    audio_path.unlink(missing_ok=True)
                    continue
                audio_seconds += duration
                if language_identifier is None:
                    language_identifier = (language_identifier_loader or _download_language_identifier)(cache_dir)
                started_language_id = time.perf_counter()
                try:
                    language_prediction = _identify_audio_language(language_identifier, audio_path)
                except Exception:
                    inference_seconds += time.perf_counter() - started_language_id
                    language_id_failures["classification_error"] += 1
                    audio_path.unlink(missing_ok=True)
                    continue
                inference_seconds += time.perf_counter() - started_language_id
                try:
                    confidence = float(language_prediction.confidence)
                except (TypeError, ValueError):
                    confidence = float("nan")
                if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
                    language_id_failures["classification_error"] += 1
                    audio_path.unlink(missing_ok=True)
                    continue
                raw_language = str(
                    getattr(language_prediction, "raw_language", None) or language_prediction.language
                ).casefold()
                safe_label = (
                    raw_language if 1 <= len(raw_language) <= 32 and raw_language.isascii()
                    and raw_language.replace("_", "").replace("-", "").isalnum()
                    else "other"
                )
                language_id_predicted_label_counts[safe_label] = (
                    language_id_predicted_label_counts.get(safe_label, 0) + 1
                )
                if (
                    language_prediction.language != "fa"
                    or confidence < language_id_confidence_threshold
                ):
                    abstention_reason = getattr(language_prediction, "abstention_reason", None)
                    if raw_language in {"ar", "arabic"}:
                        language_id_failures["arabic"] += 1
                    elif abstention_reason == "out_of_inventory":
                        language_id_failures["out_of_inventory"] += 1
                    elif abstention_reason == "low_confidence" or confidence < language_id_confidence_threshold:
                        language_id_failures["low_confidence"] += 1
                    else:
                        language_id_failures["other_or_undetermined"] += 1
                    audio_path.unlink(missing_ok=True)
                    continue
                selected.append((reference, audio_path, duration, confidence))
                if len(selected) == max_clips:
                    break

            selected_sample_count = len(selected)
            selection_shortfall_count = max_clips - selected_sample_count
            if selected:
                if model is None:
                    if model_loader is None:
                        raise ValueError("a model or model_loader is required")
                    model_dir = model_loader(cache_dir)
                    processor, model = _load_model_from_directory(model_dir)
                if processor is None:
                    raise ValueError("a native Transformers processor is required with an injected model")

            for reference, audio_path, duration, _confidence in selected:
                started_inference = time.perf_counter()
                try:
                    parsed = _transcribe_audio(model, processor, audio_path, language=FORCED_LANGUAGE)
                    hypothesis = _parse_persian_transcription(parsed)
                except RuntimeError as exc:
                    if "empty Persian transcription" in str(exc):
                        transcription_failures["empty_output"] += 1
                    elif "unexpected language" in str(exc):
                        transcription_failures["unexpected_language"] += 1
                    else:
                        transcription_failures["inference_error"] += 1
                    inference_seconds += time.perf_counter() - started_inference
                    continue
                except Exception:
                    transcription_failures["inference_error"] += 1
                    inference_seconds += time.perf_counter() - started_inference
                    continue
                inference_seconds += time.perf_counter() - started_inference
                references.append(reference)
                hypotheses.append(hypothesis)
                if intermediate_dir is not None:
                    alignment_rows.append(
                        {"audio_path": str(audio_path.resolve()), "transcript": hypothesis, "manifest_id": manifest_id, "audio_sha256": hashlib.sha256(audio_path.read_bytes()).hexdigest()}
                    )

        complete_sample = (
            selected_sample_count == max_clips
            and selection_shortfall_count == 0
            and len(references) == max_clips
        )
        if intermediate_dir is not None and complete_sample:
            if len(alignment_rows) != max_clips:
                raise RuntimeError("alignment input must contain the exact complete ASR sample")
            manifest_path = intermediate_dir / "alignment_input.jsonl"
            manifest_path.write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in alignment_rows),
                encoding="utf-8",
            )
            manifest_sha256 = hashlib.sha256(manifest_path.read_bytes()).hexdigest()

        metrics = corpus_error_rates(references, hypotheses) if complete_sample else None
        try:
            import torch
            torch_version = str(torch.__version__)
        except ImportError:
            torch_version = "not-installed"
        try:
            from importlib.metadata import version
            transformers_version = version("transformers")
            speechbrain_version = version("speechbrain")
            torchaudio_version = version("torchaudio")
            huggingface_hub_version = version("huggingface-hub")
        except Exception:
            transformers_version = speechbrain_version = torchaudio_version = huggingface_hub_version = "unknown"
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak_rss_bytes = int(peak if __import__("sys").platform == "darwin" else peak * 1024)
        report = build_report(
            metrics=metrics,
            manifest_id=manifest_id,
            manifest_sha256=manifest_sha256,
            sample_count=len(references),
            requested_sample_count=max_clips,
            selected_sample_count=selected_sample_count,
            selection_shortfall_count=selection_shortfall_count,
            candidate_scan_limit=candidate_scan_limit,
            candidate_rows_scanned=candidate_rows_scanned,
            duration_rejected_count=duration_rejected_count,
            duration_probe_failures=duration_probe_failures,
            audio_seconds=audio_seconds,
            inference_seconds=inference_seconds,
            peak_rss_bytes=peak_rss_bytes,
            torch_version=torch_version,
            transformers_version=transformers_version,
            speechbrain_version=speechbrain_version,
            torchaudio_version=torchaudio_version,
            huggingface_hub_version=huggingface_hub_version,
            language_id_failures=language_id_failures,
            language_id_predicted_label_counts=language_id_predicted_label_counts,
            transcription_failures=transcription_failures,
            reference_length_buckets={
                key: sum(1 for reference, _path, _duration, _confidence in selected
                         if _reference_length_bucket(len(normalize_text(reference).split())) == key)
                for key in REFERENCE_LENGTH_BUCKET_KEYS
            },
            language_id_confidence_bands={
                key: sum(1 for _reference, _path, _duration, confidence in selected
                         if _lid_confidence_band(confidence) == key)
                for key in LID_CONFIDENCE_BAND_KEYS
            },
            language_id_confidence_threshold=language_id_confidence_threshold,
        )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report



def _audio_duration_seconds(path: Path) -> float:
    import wave
    try:
        with wave.open(str(path), "rb") as audio:
            frames, rate = audio.getnframes(), audio.getframerate()
        if frames > 0 and rate > 0:
            duration = frames / rate
            if math.isfinite(duration) and duration > 0:
                return duration
    except (wave.Error, OSError):
        pass
    try:
        import soundfile as sf
        info = sf.info(str(path))
        if math.isfinite(float(info.duration)) and info.duration > 0:
            return float(info.duration)
    except Exception:
        pass
    # Qwen's audio loader supports common compressed formats; FFprobe is a
    # runner dependency and avoids decoding audio into memory just for timing.
    import subprocess
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    duration = float(completed.stdout.strip())
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("audio duration must be positive")
    return duration



def _decoded_audio_duration_seconds(path: Path) -> float:
    """Return duration after the exact decoder/resampler used by the LID gate."""
    try:
        import librosa
    except ImportError:
        # The core unit-test environment intentionally omits the optional ASR
        # stack. PCM WAV has no codec delay/padding, so its frame duration is
        # the decoded duration; compressed production clips require librosa.
        if path.suffix.lower() == ".wav":
            return _audio_duration_seconds(path)
        raise

    samples, sample_rate = librosa.load(str(path), sr=LID_SAMPLE_RATE, mono=True)
    if int(sample_rate) != LID_SAMPLE_RATE or len(samples) == 0:
        raise ValueError("decoded audio must contain samples at the 16 kHz language-ID rate")
    duration = len(samples) / LID_SAMPLE_RATE
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("decoded audio duration must be positive and finite")
    return duration


def _load_model_from_directory(model_dir: Path) -> tuple[Any, Any]:
    import torch
    from transformers import AutoModelForMultimodalLM, AutoProcessor
    torch.set_num_threads(max(1, min(__import__("os").cpu_count() or 1, 4)))
    processor = AutoProcessor.from_pretrained(str(model_dir), local_files_only=True)
    model = AutoModelForMultimodalLM.from_pretrained(
        str(model_dir), dtype=torch.float32, local_files_only=True
    )
    model.to("cpu")
    model.eval()
    return processor, model


def _parse_persian_transcription(parsed: dict[str, Any]) -> str:
    language = str(parsed.get("language") or "").strip().casefold()
    if language not in {"persian", "fa"}:
        raise RuntimeError(f"Qwen3-ASR detected unexpected language for Persian audio: {language or 'unknown'}")
    transcription = str(parsed.get("transcription") or "").strip()
    if not transcription:
        raise RuntimeError("Qwen3-ASR returned an empty Persian transcription")
    return transcription


def _transcribe_audio(model: Any, processor: Any, audio_path: Path, *, language: str = FORCED_LANGUAGE) -> dict[str, str]:
    # Validate the language contract before importing or initializing the ASR runtime.
    # This keeps non-Persian requests rejected even in minimal test/audit environments.
    if not isinstance(language, str) or language.casefold() not in {"persian", "fa"}:
        raise ValueError("the Common Voice Persian evaluator only permits forced Persian decoding")
    import torch
    inputs = processor.apply_transcription_request(
        audio=str(audio_path), language=language
    ).to("cpu", model.dtype)
    with torch.inference_mode():
        output_ids = model.generate(**inputs, max_new_tokens=MAX_NEW_TOKENS, do_sample=DO_SAMPLE)
    generated_ids = output_ids[:, inputs["input_ids"].shape[1]:]
    transcription = processor.decode(generated_ids, return_format="transcription_only")[0]
    return {"language": "Persian", "transcription": str(transcription)}


def _identify_audio_language(language_identifier: Any, audio_path: Path) -> Any:
    import librosa
    samples, sample_rate = librosa.load(str(audio_path), sr=LID_SAMPLE_RATE, mono=True)
    return language_identifier.identify(samples.tolist(), sample_rate=int(sample_rate))


def _download_language_identifier(cache_dir: Path) -> Any:
    import sys
    from huggingface_hub import snapshot_download
    sys.path.insert(0, str(ROOT / "src"))
    from voxpipe.speech.language_id import SpeechBrainLanguageIdentifier
    model_dir = snapshot_download(
        repo_id=LID_MODEL_ID, revision=LID_MODEL_REVISION, cache_dir=str(cache_dir)
    )
    return SpeechBrainLanguageIdentifier(
        model_dir=model_dir, threshold=LID_CONFIDENCE_THRESHOLD,
        model_version=LID_MODEL_REVISION, supported_languages=frozenset({"fa", "ar"}),
    )


def _download_model(cache_dir: Path) -> Path:
    from huggingface_hub import snapshot_download
    return Path(snapshot_download(
        repo_id=MODEL_ID, revision=MODEL_REVISION, cache_dir=str(cache_dir)
    ))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--cache-dir", type=Path, default=Path.home() / ".cache" / "huggingface")
    parser.add_argument("--max-clips", type=int, default=MAX_CLIPS)
    parser.add_argument("--candidate-scan-limit", type=int, default=CANDIDATE_SCAN_LIMIT)
    parser.add_argument("--intermediate-dir", type=Path)
    args = parser.parse_args()
    report = run_evaluation(
        args.archive, args.output, args.cache_dir, max_clips=args.max_clips,
        model_loader=_download_model, language_identifier_loader=_download_language_identifier,
        candidate_scan_limit=args.candidate_scan_limit, intermediate_dir=args.intermediate_dir,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

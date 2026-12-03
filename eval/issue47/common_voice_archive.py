"""Download and verify the complete official Common Voice Persian archive."""
from __future__ import annotations

import argparse
import email.utils
import hashlib
import json
import shutil
import tarfile
import time
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
DATASET_ID = "cmu5xazgy00finq074vaqo1b3"
DATASET_NAME = "Common Voice Scripted Speech 27.0 - Persian"
DATASET_VERSION = "cv-corpus-27.0-2026-09-11"
RELEASE_DATE = "2026-09-17"
DATASET_URL = f"https://mozilladatacollective.com/datasets/{DATASET_ID}"
DEFAULT_OUTPUT = ROOT / "eval" / "artifacts" / "issue47" / "common_voice_archive.json"
DEFAULT_FAILURE_OUTPUT = ROOT / "eval" / "artifacts" / "issue47" / "common_voice_archive_failure.json"
FAILURE_SCHEMA = ROOT / "eval" / "issue47" / "common_voice_archive_failure.schema.json"
OUTPUT_SCHEMA = ROOT / "eval" / "issue47" / "common_voice_archive.schema.json"
MAX_ARCHIVE_BYTES = 12 * 1024 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 128 * 1024 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 500_000
AUDIO_SUFFIXES = {".mp3", ".wav", ".ogg", ".flac", ".m4a"}


def _sdk_version() -> str:
    try:
        return version("datacollective")
    except PackageNotFoundError:
        return "not-installed"


def _value(details: Any, key: str) -> Any:
    return details.get(key) if isinstance(details, dict) else getattr(details, key, None)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_dataset_details(details: Any) -> dict[str, Any]:
    actual = {
        "id": _value(details, "id"),
        "locale": _value(details, "locale"),
        "task": _value(details, "task"),
        "license": _value(details, "licenseAbbreviation"),
        "name": _value(details, "name"),
    }
    expected = {"id": DATASET_ID, "locale": "fa", "task": "ASR", "license": "CC0-1.0", "name": DATASET_NAME}
    mismatches = [key for key, value in expected.items() if actual[key] != value]
    if mismatches:
        raise ValueError(f"Mozilla dataset metadata mismatch for: {', '.join(mismatches)}")
    return {
        "dataset_archive_size_bytes": int(_value(details, "sizeBytes")) if _value(details, "sizeBytes") else None,
        "dataset_archive_checksum": _value(details, "checksum"),
    }


def _inspect_archive(path: Path) -> tuple[int, int, int]:
    size = path.stat().st_size
    if size <= 0 or size > MAX_ARCHIVE_BYTES:
        raise ValueError("full Common Voice archive is empty or exceeds the 12 GiB safety limit")
    audio_count = metadata_count = total_uncompressed = member_count = 0
    with tarfile.open(path, mode="r:gz") as archive:
        for member in archive:
            member_count += 1
            if member_count > MAX_ARCHIVE_MEMBERS:
                raise ValueError("Common Voice archive exceeds the 500,000-member safety limit")
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError("Common Voice archive contains unsupported links or device entries")
            if not member.isfile():
                continue
            total_uncompressed += member.size
            if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
                raise ValueError("Common Voice archive exceeds the 128 GiB uncompressed safety limit")
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError("Common Voice archive contains an unsafe path")
            if name.suffix.lower() in AUDIO_SUFFIXES:
                audio_count += 1
            elif name.suffix.lower() == ".tsv":
                metadata_count += 1
    if audio_count < 1 or metadata_count < 1:
        raise ValueError("Common Voice archive must contain audio and TSV metadata")
    return size, audio_count, metadata_count


def build_report(*, archive_name: str, archive_size_bytes: int, archive_sha256: str,
                 audio_file_count: int, metadata_file_count: int, download_seconds: float,
                 dataset_archive_size_bytes: int | None, dataset_archive_checksum: str | None) -> dict[str, Any]:
    result = {
        "schema_version": 1, "status": "downloaded", "dataset_id": DATASET_ID,
        "dataset_name": DATASET_NAME, "dataset_version": DATASET_VERSION,
        "release_date": RELEASE_DATE, "locale": "fa", "task": "ASR", "license": "CC0-1.0",
        "source_kind": "scripted_read_speech", "source_url": DATASET_URL,
        "recorded_hours": 431.44, "validated_hours": 373.15, "clip_count": 395173,
        "speaker_count": 4668, "dataset_archive_size_bytes": dataset_archive_size_bytes,
        "dataset_archive_checksum": dataset_archive_checksum, "downloaded_at": datetime.now(UTC).isoformat(),
        "sdk_version": _sdk_version(), "archive_name": archive_name,
        "archive_size_bytes": archive_size_bytes, "archive_sha256": archive_sha256,
        "audio_file_count": audio_file_count, "metadata_file_count": metadata_file_count,
        "download_seconds": round(download_seconds, 4),
        "warnings": [
            "The complete official Common Voice Persian archive was downloaded to job-local temporary storage.",
            "Only aggregate archive provenance is recorded here. The separate evaluation stage runs WhisperX on the exact accepted Qwen hypotheses; read-speech diarization remains not evaluated.",
            "Common Voice is scripted read-speech, not natural conversation or human gold.",
            "Raw audio, transcripts, speaker identifiers and the archive are never uploaded or committed.",
            "Dataset license is CC0-1.0; this does not establish individual consent for natural-conversation use.",
        ],
    }
    schema = json.loads(OUTPUT_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(result)
    return result


def _is_rate_limit_error(error: Exception) -> bool:
    """Recognize only explicit publisher/API rate-limit responses."""
    if type(error).__name__ == "RateLimitError":
        return True
    status = getattr(error, "status_code", None)
    response = getattr(error, "response", None)
    return status == 429 or getattr(response, "status_code", None) == 429


class RateLimitDeferredError(RuntimeError):
    """Publisher requested a wait longer than this job's bounded retry budget."""

    def __init__(self, retry_after_seconds: int | None, attempts_used: int):
        super().__init__("publisher rate limit requires deferred retry")
        self.retry_after_seconds = retry_after_seconds
        self.attempts_used = attempts_used


def _retry_after_seconds(error: Exception, *, now: datetime | None = None) -> int | None:
    """Read Retry-After from common SDK exception/response shapes without logging it."""
    candidates: list[Any] = [getattr(error, "retry_after", None), getattr(error, "retry_after_seconds", None)]
    response = getattr(error, "response", None)
    for source in (error, response):
        headers = getattr(source, "headers", None)
        if headers is not None:
            try:
                candidates.append(headers.get("Retry-After") or headers.get("retry-after"))
            except AttributeError:
                pass
    for candidate in candidates:
        if candidate is None:
            continue
        try:
            return max(0, int(float(candidate)))
        except (TypeError, ValueError, OverflowError):
            try:
                parsed = email.utils.parsedate_to_datetime(str(candidate))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                reference = now or datetime.now(UTC)
                return max(0, int((parsed - reference).total_seconds()))
            except (TypeError, ValueError, OverflowError):
                continue
    return None


def build_failure_report(error: Exception) -> dict[str, Any]:
    """Build sanitized failure provenance; never serialize exception text or response data."""
    rate_limited = _is_rate_limit_error(error) or isinstance(error, RateLimitDeferredError)
    report: dict[str, Any] = {
        "schema_version": 1,
        "status": "failed",
        "dataset_id": DATASET_ID,
        "failure_category": "publisher_rate_limited" if rate_limited else (
            "publisher_access_denied" if isinstance(error, PermissionError) else "download_or_validation_failed"
        ),
        "error_type": type(error).__name__[:80],
    }
    retry_after = _retry_after_seconds(error)
    if retry_after is not None:
        report["retry_after_seconds"] = retry_after
    if isinstance(error, RateLimitDeferredError):
        report["attempt_count"] = error.attempts_used
    schema = json.loads(FAILURE_SCHEMA.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(report)
    return report


def _retry_rate_limited(
    operation: Any, *, attempts: int = 5, sleep: Any = time.sleep,
    max_inline_wait_seconds: int = 30,
) -> Any:
    """Honor publisher Retry-After; defer rather than retrying beyond the bounded job budget."""
    if attempts < 1 or max_inline_wait_seconds < 0:
        raise ValueError("attempts must be positive and max_inline_wait_seconds non-negative")
    for attempt in range(attempts):
        try:
            return operation()
        except Exception as error:
            if not _is_rate_limit_error(error):
                raise
            retry_after = _retry_after_seconds(error)
            delay = retry_after if retry_after is not None else min(2 ** (attempt + 1), 30)
            if delay > max_inline_wait_seconds:
                raise RateLimitDeferredError(delay, attempt + 1) from error
            if attempt + 1 == attempts:
                raise RateLimitDeferredError(retry_after, attempt + 1) from error
            print(
                f"MDC rate limit encountered; retrying publisher request "
                f"({attempt + 1}/{attempts - 1}) after {delay}s",
                flush=True,
            )
            sleep(delay)
    raise RuntimeError("unreachable rate-limit retry state")


def _download_archive_with_retries(download_dataset: Any, download_directory: Path,
                                   *, sleep: Any = time.sleep) -> Path:
    """Retry explicit rate limits while isolating and cleaning each partial download."""
    attempt_number = 0

    def download_once() -> Path:
        nonlocal attempt_number
        attempt_number += 1
        attempt_directory = download_directory / f"attempt-{attempt_number}"
        attempt_directory.mkdir(parents=True, exist_ok=False)
        try:
            result = Path(download_dataset(
                DATASET_ID, download_directory=str(attempt_directory), show_progress=False,
                enable_logging=False, extract=False, max_download_attempts=1,
            ))
            if not result.is_file():
                raise ValueError("Mozilla SDK returned a missing archive path")
            return result
        except Exception:
            shutil.rmtree(attempt_directory, ignore_errors=True)
            raise

    return _retry_rate_limited(download_once, attempts=5, sleep=sleep)


def run_download(output_path: Path, download_directory: Path) -> tuple[dict[str, Any], Path]:
    from datacollective import download_dataset, get_dataset_details

    details = _retry_rate_limited(lambda: get_dataset_details(DATASET_ID))
    metadata = _validate_dataset_details(details)
    download_directory.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    archive_path = _download_archive_with_retries(download_dataset, download_directory)
    elapsed = time.perf_counter() - started
    size, audio_count, metadata_count = _inspect_archive(archive_path)
    actual_sha256 = _sha256_file(archive_path)
    expected_size = metadata["dataset_archive_size_bytes"]
    if expected_size is not None and size != expected_size:
        raise ValueError(f"Downloaded archive size mismatch: expected {expected_size}, received {size}")
    expected_checksum = metadata["dataset_archive_checksum"]
    if isinstance(expected_checksum, str) and len(expected_checksum) == 64:
        if actual_sha256.lower() != expected_checksum.lower():
            raise ValueError("Downloaded archive SHA-256 does not match Mozilla metadata")
    report = build_report(
        archive_name=archive_path.name, archive_size_bytes=size, archive_sha256=actual_sha256,
        audio_file_count=audio_count, metadata_file_count=metadata_count, download_seconds=elapsed,
        **metadata,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report, archive_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--download-directory", type=Path, required=True)
    parser.add_argument("--failure-output", type=Path, default=DEFAULT_FAILURE_OUTPUT)
    args = parser.parse_args()
    try:
        report, archive = run_download(args.output, args.download_directory)
    except Exception as exc:
        args.failure_output.parent.mkdir(parents=True, exist_ok=True)
        failure = build_failure_report(exc)
        args.failure_output.write_text(json.dumps(failure, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if isinstance(exc, PermissionError):
            print("MDC denied full-archive access (HTTP 403). Check the API-key owner's profile, terms acceptance and dataset access approval.", flush=True)
            return 3
        if isinstance(exc, RateLimitDeferredError):
            requested = f"; publisher requested {exc.retry_after_seconds}s" if exc.retry_after_seconds is not None else ""
            print(f"MDC rate limit requires deferred retry after {exc.attempts_used} attempts{requested}.", flush=True)
            return 4
        print(f"Common Voice full-archive download/validation failed: {type(exc).__name__}", flush=True)
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"archive={archive.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Evaluate a private user-owned ASR corpus with the local VoxPipe adapter.

The public speech-corpus-manifest.v1 remains unchanged. This runner accepts a
separate versioned local resource map, verifies every resource before inference,
uses the existing SpeechToTextPort and benchmark_stt scorer, and writes private
per-item outputs only to an explicitly selected local directory.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path, PureWindowsPath
from typing import Any, Iterator
from uuid import NAMESPACE_URL, uuid5

REPO_ROOT = Path(__file__).resolve().parents[1]
for import_root in (REPO_ROOT, REPO_ROOT / "src"):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))

from jsonschema import validate as validate_json_schema

from scripts.benchmark_stt import score
from scripts.validate_corpus_manifest import validate_manifest
from voxpipe.speech.contracts import TranscriptionError, TranscriptionRequest
from voxpipe.speech.faster_whisper import FasterWhisperAdapter
from voxpipe.speech.observability import SpeechToTextService

MAX_MANIFEST_BYTES = 16 * 1024 * 1024
MAX_RESOURCE_MAP_BYTES = 16 * 1024 * 1024
MAX_ITEMS = 10_000
MAX_AUDIO_BYTES = 512 * 1024 * 1024
MAX_REFERENCE_BYTES = 1024 * 1024
MAX_TOTAL_AUDIO_BYTES = 4 * 1024 * 1024 * 1024
MAX_ITEM_DURATION_MS = 4 * 60 * 60 * 1000
MAX_TOTAL_DURATION_MS = 6 * 60 * 60 * 1000
MAX_TOTAL_REFERENCE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_TEXT_BYTES = 128 * 1024 * 1024

AUDIO_MIME_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".webm": "audio/webm",
}
IDENTIFIER = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")
MODEL_REVISION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
LANGUAGE_TAG = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


class EvaluationError(RuntimeError):
    """Stable local evaluation error that never includes private paths or text."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_json_file(path: str | Path, *, maximum_bytes: int) -> tuple[bytes, dict[str, Any]]:
    source = Path(path)
    try:
        info = source.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise EvaluationError("INPUT_NOT_REGULAR_FILE")
        if info.st_size > maximum_bytes:
            raise EvaluationError("INPUT_TOO_LARGE")
        raw = source.read_bytes()
        if len(raw) > maximum_bytes:
            raise EvaluationError("INPUT_TOO_LARGE")
        value = json.loads(raw)
    except EvaluationError:
        raise
    except json.JSONDecodeError:
        raise EvaluationError("INPUT_INVALID_JSON") from None
    except OSError:
        raise EvaluationError("INPUT_UNREADABLE") from None
    if not isinstance(value, dict):
        raise EvaluationError("INPUT_INVALID_SHAPE")
    return raw, value


def _relative_parts(value: str) -> tuple[str, ...]:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 1024
        or "\x00" in value
        or "\\" in value
        or value.startswith("/")
    ):
        raise EvaluationError("RESOURCE_PATH_INVALID")
    windows_path = PureWindowsPath(value)
    if windows_path.is_absolute() or windows_path.drive:
        raise EvaluationError("RESOURCE_PATH_INVALID")
    parts = value.split("/")
    if any(part in {"", ".", ".."} or ":" in part for part in parts):
        raise EvaluationError("RESOURCE_PATH_INVALID")
    return tuple(parts)


@contextmanager
def _open_corpus_root(path: str | Path) -> Iterator[tuple[Path, int | None]]:
    source = Path(path)
    if source.is_symlink():
        raise EvaluationError("CORPUS_ROOT_INVALID")
    try:
        root = source.resolve(strict=True)
        if not root.is_dir():
            raise EvaluationError("CORPUS_ROOT_INVALID")
        root_fd: int | None = None
        if (
            os.open in getattr(os, "supports_dir_fd", set())
            and hasattr(os, "O_NOFOLLOW")
            and hasattr(os, "O_DIRECTORY")
        ):
            root_fd = os.open(
                root,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
            )
    except EvaluationError:
        raise
    except OSError:
        raise EvaluationError("CORPUS_ROOT_INVALID") from None
    try:
        yield root, root_fd
    finally:
        if root_fd is not None:
            os.close(root_fd)


def _read_beneath(
    root: Path,
    root_fd: int | None,
    relative_path: str,
    *,
    maximum_bytes: int,
) -> bytes:
    parts = _relative_parts(relative_path)
    if root_fd is not None:
        parent_fd = os.dup(root_fd)
        try:
            for part in parts[:-1]:
                child_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=parent_fd,
                )
                os.close(parent_fd)
                parent_fd = child_fd
            file_fd = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW,
                dir_fd=parent_fd,
            )
            try:
                info = os.fstat(file_fd)
                if not stat.S_ISREG(info.st_mode):
                    raise EvaluationError("RESOURCE_NOT_REGULAR_FILE")
                if info.st_size > maximum_bytes:
                    raise EvaluationError("RESOURCE_TOO_LARGE")
                chunks: list[bytes] = []
                total = 0
                while True:
                    chunk = os.read(file_fd, min(1024 * 1024, maximum_bytes + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > maximum_bytes:
                        raise EvaluationError("RESOURCE_TOO_LARGE")
                    chunks.append(chunk)
                return b"".join(chunks)
            finally:
                os.close(file_fd)
        except EvaluationError:
            raise
        except FileNotFoundError:
            raise EvaluationError("RESOURCE_MISSING") from None
        except OSError as exc:
            if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
                raise EvaluationError("RESOURCE_PATH_INVALID") from None
            raise EvaluationError("RESOURCE_UNREADABLE") from None
        finally:
            os.close(parent_fd)

    current = root
    try:
        for part in parts:
            current = current / part
            if current.is_symlink():
                raise EvaluationError("RESOURCE_PATH_INVALID")
        resolved = current.resolve(strict=True)
        if not resolved.is_relative_to(root):
            raise EvaluationError("RESOURCE_PATH_INVALID")
        if not resolved.is_file():
            raise EvaluationError("RESOURCE_NOT_REGULAR_FILE")
        if resolved.stat().st_size > maximum_bytes:
            raise EvaluationError("RESOURCE_TOO_LARGE")
        with resolved.open("rb") as stream:
            data = stream.read(maximum_bytes + 1)
        if len(data) > maximum_bytes:
            raise EvaluationError("RESOURCE_TOO_LARGE")
        return data
    except EvaluationError:
        raise
    except FileNotFoundError:
        raise EvaluationError("RESOURCE_MISSING") from None
    except OSError:
        raise EvaluationError("RESOURCE_UNREADABLE") from None


def _load_inputs(
    *,
    corpus_root: str | Path,
    manifest_path: str | Path,
    resource_map_path: str | Path,
    split: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], str, str, str]:
    manifest_raw, manifest = _read_json_file(
        manifest_path, maximum_bytes=MAX_MANIFEST_BYTES
    )
    resource_map_raw, resource_map = _read_json_file(
        resource_map_path, maximum_bytes=MAX_RESOURCE_MAP_BYTES
    )
    try:
        manifest_schema = json.loads(
            (REPO_ROOT / "contracts/schemas/speech-corpus-manifest.v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        validate_manifest(manifest, manifest_schema)
    except Exception:
        raise EvaluationError("MANIFEST_INVALID") from None
    try:
        map_schema = json.loads(
            (REPO_ROOT / "contracts/schemas/local-asr-resource-map.v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        validate_json_schema(instance=resource_map, schema=map_schema)
    except Exception:
        raise EvaluationError("RESOURCE_MAP_INVALID") from None

    manifest_sha256 = _sha256(manifest_raw)
    resource_map_sha256 = _sha256(resource_map_raw)
    if resource_map["manifest_sha256"] != manifest_sha256:
        raise EvaluationError("MANIFEST_DIGEST_MISMATCH")
    if manifest.get("task") != "asr":
        raise EvaluationError("UNSUPPORTED_TASK")
    if not isinstance(split, str) or not split or manifest.get("split") != split:
        raise EvaluationError("SPLIT_MISMATCH")
    if len(manifest["items"]) > MAX_ITEMS:
        raise EvaluationError("CORPUS_TOO_LARGE")

    manifest_by_id = {item["sample_id"]: item for item in manifest["items"]}
    map_by_id: dict[str, dict[str, str]] = {}
    used_paths: set[str] = set()
    for entry in resource_map["items"]:
        sample_id = entry["sample_id"]
        if sample_id in map_by_id:
            raise EvaluationError("DUPLICATE_SAMPLE_ID")
        for field in ("audio_path", "reference_path"):
            relative = entry[field]
            _relative_parts(relative)
            if relative in used_paths:
                raise EvaluationError("DUPLICATE_RESOURCE_PATH")
            used_paths.add(relative)
        map_by_id[sample_id] = entry
    if set(map_by_id) != set(manifest_by_id):
        raise EvaluationError("RESOURCE_MAP_INCOMPLETE")

    prepared: list[dict[str, Any]] = []
    total_audio_bytes = 0
    total_reference_bytes = 0
    total_duration_ms = 0
    with _open_corpus_root(corpus_root) as (root, root_fd):
        for manifest_item in manifest["items"]:
            sample_id = manifest_item["sample_id"]
            mapping = map_by_id[sample_id]
            suffix = Path(mapping["audio_path"]).suffix.lower()
            if suffix not in AUDIO_MIME_TYPES:
                raise EvaluationError("UNSUPPORTED_AUDIO_FORMAT")
            if not LANGUAGE_TAG.fullmatch(manifest_item["language"]):
                raise EvaluationError("MANIFEST_INVALID")
            duration_ms = manifest_item["duration_ms"]
            if duration_ms > MAX_ITEM_DURATION_MS:
                raise EvaluationError("ITEM_DURATION_LIMIT_EXCEEDED")
            total_duration_ms += duration_ms
            if total_duration_ms > MAX_TOTAL_DURATION_MS:
                raise EvaluationError("CORPUS_DURATION_LIMIT_EXCEEDED")

            audio_bytes = _read_beneath(
                root, root_fd, mapping["audio_path"], maximum_bytes=MAX_AUDIO_BYTES
            )
            reference_bytes = _read_beneath(
                root, root_fd, mapping["reference_path"], maximum_bytes=MAX_REFERENCE_BYTES
            )
            if not audio_bytes:
                raise EvaluationError("AUDIO_EMPTY")
            if not reference_bytes:
                raise EvaluationError("REFERENCE_EMPTY")
            total_audio_bytes += len(audio_bytes)
            total_reference_bytes += len(reference_bytes)
            if total_audio_bytes > MAX_TOTAL_AUDIO_BYTES:
                raise EvaluationError("CORPUS_AUDIO_LIMIT_EXCEEDED")
            if total_reference_bytes > MAX_TOTAL_REFERENCE_BYTES:
                raise EvaluationError("CORPUS_REFERENCE_LIMIT_EXCEEDED")
            if _sha256(audio_bytes) != manifest_item["audio_sha256"]:
                raise EvaluationError("AUDIO_HASH_MISMATCH")
            if _sha256(reference_bytes) != manifest_item["reference_sha256"]:
                raise EvaluationError("REFERENCE_HASH_MISMATCH")
            try:
                reference = reference_bytes.decode("utf-8")
            except UnicodeDecodeError:
                raise EvaluationError("REFERENCE_INVALID_ENCODING") from None
            if not reference.strip() or "\x00" in reference:
                raise EvaluationError("REFERENCE_INVALID")
            prepared.append(
                {
                    "manifest_item": manifest_item,
                    "mapping": mapping,
                    "reference": reference,
                    "audio_mime_type": AUDIO_MIME_TYPES[suffix],
                }
            )

    resource_set = [
        {
            "sample_id": item["sample_id"],
            "audio_sha256": item["audio_sha256"],
            "reference_sha256": item["reference_sha256"],
        }
        for item in sorted(manifest["items"], key=lambda value: value["sample_id"])
    ]
    resource_set_sha256 = _sha256(
        json.dumps(resource_set, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    )
    return (
        manifest,
        prepared,
        manifest_sha256,
        resource_map_sha256,
        resource_set_sha256,
    )


def _write_private_file(path: Path, content: str) -> None:
    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def _create_private_output_dir(path: str | Path) -> Path:
    requested = Path(path)
    if requested.name in {"", ".", ".."} or requested.exists() or requested.is_symlink():
        raise EvaluationError("OUTPUT_PATH_UNAVAILABLE")
    try:
        parent = requested.parent.resolve(strict=True)
        if not parent.is_dir():
            raise EvaluationError("OUTPUT_PATH_UNAVAILABLE")
        output = parent / requested.name
        output.mkdir(mode=0o700, exist_ok=False)
        if os.name == "posix":
            os.chmod(output, 0o700)
        return output
    except EvaluationError:
        raise
    except OSError:
        raise EvaluationError("OUTPUT_PATH_UNAVAILABLE") from None


def run_local_evaluation(
    *,
    corpus_root: str | Path,
    manifest_path: str | Path,
    resource_map_path: str | Path,
    split: str,
    output_dir: str | Path,
    adapter: Any,
    model_id: str,
    model_revision: str,
    device: str = "cpu",
    compute_type: str = "int8",
    beam_size: int = 5,
    vad_filter: bool = True,
) -> dict[str, Any]:
    """Run one private ASR evaluation using an injected provider-neutral adapter."""
    if not IDENTIFIER.fullmatch(model_id):
        raise EvaluationError("MODEL_ID_INVALID")
    if not MODEL_REVISION.fullmatch(model_revision):
        raise EvaluationError("MODEL_REVISION_INVALID")
    if not isinstance(beam_size, int) or isinstance(beam_size, bool) or not 1 <= beam_size <= 10:
        raise EvaluationError("MODEL_CONFIGURATION_INVALID")
    if not isinstance(vad_filter, bool):
        raise EvaluationError("MODEL_CONFIGURATION_INVALID")
    provider = getattr(adapter, "provider_name", None)
    if not isinstance(provider, str) or not provider.strip() or len(provider) > 128:
        raise EvaluationError("PROVIDER_INVALID")

    (
        manifest,
        prepared,
        manifest_sha256,
        resource_map_sha256,
        resource_set_sha256,
    ) = _load_inputs(
        corpus_root=corpus_root,
        manifest_path=manifest_path,
        resource_map_path=resource_map_path,
        split=split,
    )

    service = SpeechToTextService(adapter)
    scoring_rows: list[dict[str, Any]] = []
    private_rows: list[dict[str, Any]] = []
    total_text_bytes = 0
    with _open_corpus_root(corpus_root) as (root, root_fd):
        for item in prepared:
            manifest_item = item["manifest_item"]
            mapping = item["mapping"]
            audio_bytes = _read_beneath(
                root, root_fd, mapping["audio_path"], maximum_bytes=MAX_AUDIO_BYTES
            )
            audio_sha256 = _sha256(audio_bytes)
            if audio_sha256 != manifest_item["audio_sha256"]:
                raise EvaluationError("AUDIO_CHANGED_AFTER_VALIDATION")
            asset_id = str(
                uuid5(
                    NAMESPACE_URL,
                    f"voxpipe-local-asr:{manifest_sha256}:{manifest_item['sample_id']}",
                )
            )
            request = TranscriptionRequest(
                asset_id=asset_id,
                audio_stream=BytesIO(audio_bytes),
                content_type=item["audio_mime_type"],
                audio_sha256=audio_sha256,
                language_hint=manifest_item["language"],
                word_timestamps=False,
                diarization=False,
                duration_ms=manifest_item["duration_ms"],
                idempotency_key=_sha256(
                    f"{manifest_sha256}:{manifest_item['sample_id']}:{audio_sha256}".encode("utf-8")
                ),
            )
            started = time.perf_counter()
            try:
                transcript = service.transcribe(request)
            except TranscriptionError:
                raise EvaluationError("STT_PROVIDER_FAILED") from None
            except Exception:
                raise EvaluationError("STT_PROVIDER_FAILED") from None
            inference_seconds = max(0.0, time.perf_counter() - started)
            hypothesis = transcript.text
            if not isinstance(hypothesis, str) or len(hypothesis.encode("utf-8")) > MAX_REFERENCE_BYTES:
                raise EvaluationError("HYPOTHESIS_INVALID")
            total_text_bytes += len(item["reference"].encode("utf-8")) + len(hypothesis.encode("utf-8"))
            if total_text_bytes > MAX_TOTAL_TEXT_BYTES:
                raise EvaluationError("CORPUS_TEXT_LIMIT_EXCEEDED")

            scoring_rows.append(
                {
                    "reference": item["reference"],
                    "hypothesis": hypothesis,
                    "audio_duration_seconds": manifest_item["duration_ms"] / 1000,
                    "inference_seconds": inference_seconds,
                }
            )
            private_rows.append(
                {
                    "sample_id": manifest_item["sample_id"],
                    "reference": item["reference"],
                    "hypothesis": hypothesis,
                    "audio_sha256": audio_sha256,
                    "reference_sha256": manifest_item["reference_sha256"],
                    "audio_duration_seconds": manifest_item["duration_ms"] / 1000,
                    "inference_seconds": inference_seconds,
                    "language": manifest_item["language"],
                    "provider": provider,
                    "model_id": model_id,
                    "model_revision": model_revision,
                }
            )

    try:
        metrics = score(scoring_rows)
    except Exception:
        raise EvaluationError("SCORING_FAILED") from None

    consent_note = manifest.get("consent_note")
    summary = {
        "schema_version": "1.0.0",
        "result_kind": "private-user-corpus-asr-diagnostic",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "corpus": {
            "dataset_id": manifest["dataset_id"],
            "dataset_revision": manifest["dataset_revision"],
            "config": manifest["config"],
            "task": manifest["task"],
            "split": manifest["split"],
            "license": manifest["license"],
            "attribution": manifest["attribution"],
            "consent_basis": manifest["consent_basis"],
            "consent_note_sha256": _sha256(consent_note.encode("utf-8")) if consent_note else None,
            "source_file_sha256": manifest["source_file_sha256"],
            "manifest_sha256": manifest_sha256,
            "resource_map_sha256": resource_map_sha256,
            "resource_set_sha256": resource_set_sha256,
            "samples": len(prepared),
        },
        "model": {
            "provider": provider,
            "model_id": model_id,
            "model_revision": model_revision,
            "model_revision_source": "operator-declared",
        },
        "configuration": {
            "device": device,
            "compute_type": compute_type,
            "beam_size": beam_size,
            "vad_filter": vad_filter,
            "word_timestamps": False,
            "provider_egress_enabled": False,
        },
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
        },
        "metrics": metrics,
        "normalization_note": (
            "fa-norm-v1 is Persian-oriented; use raw WER/CER when interpreting non-Persian corpora."
        ),
        "reference_claim": "user-provided reference; not independently adjudicated human gold",
        "claim_limit": "WER/CER and operational metrics describe only this supplied corpus and selected split.",
        "limitations": [
            "The supplied corpus may not be representative of natural conversations or production traffic.",
            "No diarization, VAD, medical, universal accuracy, or production-readiness claim is made.",
            "The operator-declared model revision is recorded but is not independently verified by this runner.",
        ],
        "privacy": {
            "provider_egress_enabled": False,
            "per_item_results_are_private": True,
            "raw_audio_is_not_copied_to_output": True,
            "aggregate_summary_contains_no_reference_or_hypothesis_text": True,
        },
        "result_files": ["summary.json", "results.private.jsonl"],
    }

    output = _create_private_output_dir(output_dir)
    try:
        private_jsonl = "".join(
            json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
            for row in private_rows
        )
        _write_private_file(output / "results.private.jsonl", private_jsonl)
        _write_private_file(
            output / "summary.json",
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        )
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise EvaluationError("OUTPUT_WRITE_FAILED") from None
    return summary


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--resource-map", type=Path, required=True)
    parser.add_argument("--split", required=True)
    parser.add_argument("--model-path", type=Path, required=True, help="pre-provisioned local model directory")
    parser.add_argument("--model-id", required=True, help="safe model identifier recorded in the report")
    parser.add_argument("--model-revision", required=True, help="operator-declared immutable model revision")
    parser.add_argument("--output-dir", type=Path, required=True, help="new private local output directory")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--no-vad-filter", action="store_true")
    return parser


def main(
    argv: list[str] | None = None,
    *,
    adapter_factory: Any | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    try:
        model_path = args.model_path
        if model_path.is_symlink() or not model_path.is_dir():
            raise EvaluationError("MODEL_PATH_INVALID")
        factory = adapter_factory or FasterWhisperAdapter
        adapter = factory(
            model_name=str(model_path.resolve()),
            device=args.device,
            compute_type=args.compute_type,
            local_files_only=True,
            beam_size=args.beam_size,
            vad_filter=not args.no_vad_filter,
        )
        summary = run_local_evaluation(
            corpus_root=args.corpus_root,
            manifest_path=args.manifest,
            resource_map_path=args.resource_map,
            split=args.split,
            output_dir=args.output_dir,
            adapter=adapter,
            model_id=args.model_id,
            model_revision=args.model_revision,
            device=args.device,
            compute_type=args.compute_type,
            beam_size=args.beam_size,
            vad_filter=not args.no_vad_filter,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    except EvaluationError as exc:
        print(f"local ASR evaluation failed: {exc.code}", file=sys.stderr)
        return 2
    except Exception:
        print("local ASR evaluation failed: EVALUATION_FAILED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

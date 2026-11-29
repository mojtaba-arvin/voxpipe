"""Aggregate read-speech ASR/alignment and synthetic overlap as separate evidence branches."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = ROOT / "eval" / "artifacts" / "issue47" / "report_47.json"
DEFAULT_MARKDOWN = ROOT / "eval" / "artifacts" / "issue47" / "report_47.md"
SCHEMA_PATH = ROOT / "eval" / "issue47" / "report_47.schema.json"


def _normalise_job_status(value: str) -> str:
    value = value.strip().lower()
    if value == "success":
        return "success"
    if value == "skipped":
        return "skipped"
    return "failure"


def _validate_document(value: dict[str, Any], schema_path: Path, label: str) -> None:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    errors = list(Draft202012Validator(schema).iter_errors(value))
    if errors:
        raise ValueError(f"{label} failed schema validation: {errors[0].message}")


def build_report(
    *,
    read_speech_job_status: str,
    synthetic_job_status: str,
    qwen_report: dict[str, Any] | None,
    alignment_report: dict[str, Any] | None,
    speaker_report: dict[str, Any] | None,
    overlap_manifest: dict[str, Any] | None,
    run_id: int,
    archive_report: dict[str, Any] | None = None,
    commit_sha: str,
    run_url: str,
) -> dict[str, Any]:
    read_status = _normalise_job_status(read_speech_job_status)
    synthetic_status = _normalise_job_status(synthetic_job_status)
    warnings = [
        "Common Voice is scripted read-speech, not natural conversational audio.",
        "Synthetic TTS overlap fixtures are synthetic pipeline evidence, not natural-speech or distinct-speaker diarization evidence.",
        "No medical-readiness or production-quality claim is made by this report.",
    ]

    read_metrics: dict[str, Any] | None = None
    read_failure_summary: dict[str, Any] | None = None
    if qwen_report is not None and (read_status != "success" or qwen_report.get("status") != "passed"):
        try:
            if archive_report is None:
                raise ValueError("Qwen failure diagnostics require full-archive provenance")
            _validate_document(archive_report, ROOT / "eval" / "issue47" / "common_voice_archive.schema.json", "Common Voice full-archive provenance")
            _validate_document(qwen_report, ROOT / "eval" / "issue47" / "qwen3_asr_persian.schema.json", "Qwen ASR failure report")
            if archive_report.get("status") != "downloaded":
                raise ValueError("Common Voice full archive was not downloaded")
            for key in ("dataset_id", "dataset_version", "source_kind", "locale", "license", "archive_sha256"):
                if archive_report.get(key) != qwen_report.get(key):
                    raise ValueError(f"archive/Qwen dataset provenance mismatch for {key}")
            if qwen_report.get("audio_uploaded") is not False or qwen_report.get("transcript_text_uploaded") is not False:
                raise ValueError("Qwen failure report indicates private sample content was uploaded")
            read_failure_summary = {
                "qwen_status": qwen_report["status"],
                "sample_count": qwen_report["sample_count"],
                "requested_sample_count": qwen_report["requested_sample_count"],
                "selected_sample_count": qwen_report["selected_sample_count"],
                "rejected_sample_count": qwen_report["rejected_sample_count"],
                "candidate_scan_limit": qwen_report["candidate_scan_limit"],
                "candidate_rows_scanned": qwen_report["candidate_rows_scanned"],
                "duration_rejected_count": qwen_report["duration_rejected_count"],
                "duration_probe_failures": qwen_report["duration_probe_failures"],
                "duration_shortfall_count": qwen_report["duration_shortfall_count"],
                "minimum_audio_duration_seconds": qwen_report["minimum_audio_duration_seconds"],
                "language_id_failures": qwen_report["language_id_failures"],
                "transcription_failures": qwen_report["transcription_failures"],
                "manifest_sha256_present": bool(qwen_report.get("manifest_sha256")),
                "wer": None,
                "cer": None,
            }
        except (KeyError, TypeError, ValueError) as exc:
            warnings.append(f"Qwen failure diagnostics were rejected: {exc}")

    if read_status == "success":
        try:
            if qwen_report is None or alignment_report is None or speaker_report is None or archive_report is None:
                raise ValueError("read-speech job succeeded without all four expected reports")
            _validate_document(archive_report, ROOT / "eval" / "issue47" / "common_voice_archive.schema.json", "Common Voice full-archive provenance")
            _validate_document(qwen_report, ROOT / "eval" / "issue47" / "qwen3_asr_persian.schema.json", "Qwen ASR report")
            _validate_document(alignment_report, ROOT / "eval" / "issue47" / "alignment_cv.schema.json", "alignment report")
            if archive_report.get("status") != "downloaded":
                raise ValueError("Common Voice full archive was not downloaded")
            for key in ("dataset_id", "dataset_version", "source_kind", "locale", "license"):
                if archive_report.get(key) != qwen_report.get(key):
                    raise ValueError(f"archive/Qwen dataset provenance mismatch for {key}")
            if qwen_report.get("status") != "passed":
                raise ValueError("Qwen ASR report is not passed")
            if qwen_report.get("sample_count") != 50 or alignment_report.get("clip_count") != 50:
                raise ValueError("ASR and alignment must each account for exactly 50 clips")
            if qwen_report.get("manifest_id") != alignment_report.get("manifest_id"):
                raise ValueError("ASR and alignment reports do not identify the same exact sample manifest")
            if not qwen_report.get("manifest_sha256") or qwen_report.get("manifest_sha256") != alignment_report.get("manifest_sha256"):
                raise ValueError("ASR and alignment manifest content digests do not match")
            if alignment_report.get("status") != "completed":
                raise ValueError("Persian alignment report is not completed")
            if speaker_report != {
                "schema_version": 1,
                "diarization_status": "not_evaluated_read_speech",
                "speaker_segments": [],
            }:
                raise ValueError("read-speech speaker report must explicitly contain no evaluated speaker segments")
            if qwen_report.get("audio_uploaded") is not False or qwen_report.get("transcript_text_uploaded") is not False:
                raise ValueError("Qwen report indicates private sample content was uploaded")
            if alignment_report.get("audio_uploaded") is not False or alignment_report.get("transcript_text_uploaded") is not False:
                raise ValueError("alignment report indicates private sample content was uploaded")
            read_metrics = {
                "dataset": {
                    "id": qwen_report["dataset_id"],
                    "version": qwen_report["dataset_version"],
                    "source_kind": qwen_report["source_kind"],
                    "locale": qwen_report["locale"],
                    "license": qwen_report["license"],
                    "task": archive_report["task"],
                    "source_url": archive_report["source_url"],
                    "release_date": archive_report["release_date"],
                    "recorded_hours": archive_report["recorded_hours"],
                    "validated_hours": archive_report["validated_hours"],
                    "clip_count": archive_report["clip_count"],
                    "speaker_count": archive_report["speaker_count"],
                    "full_archive": {
                        "name": archive_report["archive_name"],
                        "size_bytes": archive_report["archive_size_bytes"],
                        "sha256": archive_report["archive_sha256"],
                        "audio_file_count": archive_report["audio_file_count"],
                        "metadata_file_count": archive_report["metadata_file_count"],
                        "download_seconds": archive_report["download_seconds"],
                    },
                },
                "asr_model": {
                    "id": qwen_report["model_id"],
                    "revision": qwen_report["model_revision"],
                    "license": qwen_report["model_license"],
                    "device": qwen_report["device"],
                    "compute_type": qwen_report["compute_type"],
                },
                "sample_count": qwen_report["sample_count"],
                "wer": qwen_report["wer"],
                "cer": qwen_report["cer"],
                "alignment_model": {
                    "id": alignment_report["model_id"],
                    "revision": alignment_report["model_revision"],
                    "license": alignment_report["model_license"],
                    "whisperx_version": alignment_report["whisperx_version"],
                    "python_version": alignment_report["python_version"],
                    "torch_version": alignment_report["torch_version"],
                    "torchaudio_version": alignment_report["torchaudio_version"],
                    "device": alignment_report["device"],
                    "model_dtype": alignment_report["model_dtype"],
                    "batch_size": alignment_report["batch_size"],
                },
                "alignment_coverage": alignment_report["alignment_coverage"],
                "aligned_clip_count": alignment_report["aligned_clip_count"],
                "failed_clip_count": alignment_report["failed_clip_count"],
                "unaligned_word_count": alignment_report["unaligned_word_count"],
                "timestamp_validation_failure_count": alignment_report["timestamp_validation_failure_count"],
                "missing_word_timestamp_count": alignment_report["missing_word_timestamp_count"],
                "diarization_status": "not_evaluated_read_speech",
            }
        except (KeyError, TypeError, ValueError) as exc:
            read_status = "failure"
            warnings.append(f"Read-speech evidence was rejected: {exc}")

    synthetic_metrics: dict[str, Any] | None = None
    if synthetic_status == "success":
        try:
            if overlap_manifest is None:
                raise ValueError("synthetic overlap job succeeded without its manifest")
            _validate_document(
                overlap_manifest,
                ROOT / "eval" / "issue47" / "overlap_manifest.schema.json",
                "synthetic overlap manifest",
            )
            if overlap_manifest.get("audio_artifact_uploaded") is not False:
                raise ValueError("synthetic overlap report indicates audio artifacts were uploaded")
            if overlap_manifest.get("transcript_text_uploaded") is not False:
                raise ValueError("synthetic overlap report indicates transcript text was uploaded")
            synthetic_metrics = {
                "conversation_count": overlap_manifest["conversation_count"],
                "overlap_count": overlap_manifest["overlap_count"],
                "mean_overlap_seconds": overlap_manifest["mean_overlap_seconds"],
                "audio_files_persisted": overlap_manifest["audio_files_persisted"],
                "audio_artifact_uploaded": overlap_manifest["audio_artifact_uploaded"],
            }
        except (KeyError, TypeError, ValueError) as exc:
            synthetic_status = "failure"
            warnings.append(f"Synthetic overlap evidence was rejected: {exc}")

    if read_status == "success" and synthetic_status == "success":
        status = "success"
    elif read_status == "skipped" and synthetic_status == "skipped":
        status = "skipped"
    else:
        status = "failure"

    report = {
        "schema_version": 1,
        "status": status,
        "run_id": run_id,
        "commit_sha": commit_sha,
        "workflow_run_url": run_url,
        "read_speech": {
            "status": read_status,
            "artifact_name": "persian-read-speech-evaluation" if qwen_report is not None else None,
            "metrics": read_metrics,
            "failure_summary": read_failure_summary,
        },
        "synthetic_overlap": {
            "status": synthetic_status,
            "artifact_name": "synthetic-overlap-annotations" if synthetic_job_status == "success" else None,
            "metrics": synthetic_metrics,
        },
        "natural_conversation_evidence": False,
        "medical_readiness_claim": False,
        "warnings": warnings,
    }
    _validate_document(report, SCHEMA_PATH, "speech aggregate report")
    return report


def render_markdown(report: dict[str, Any]) -> str:
    read = report["read_speech"]
    synthetic = report["synthetic_overlap"]
    lines = [
        "## Group C — speech evaluation aggregation",
        "",
        f"- Overall group status: **{report['status']}**",
        f"- Read-speech ASR/alignment: **{read['status']}**",
        f"- Synthetic overlap: **{synthetic['status']}**",
        f"- Run: [#{report['run_id']}]({report['workflow_run_url']})",
        "",
    ]
    if read["metrics"]:
        metrics = read["metrics"]
        lines.extend([
            f"- Dataset: {metrics['dataset']['id']} ({metrics['dataset']['version']}, {metrics['dataset']['license']})",
            f"- Full archive: {metrics['dataset']['full_archive']['name']} ({metrics['dataset']['full_archive']['size_bytes']} bytes; {metrics['dataset']['full_archive']['audio_file_count']} audio files; SHA-256 {metrics['dataset']['full_archive']['sha256']})",
            f"- ASR model: {metrics['asr_model']['id']}@{metrics['asr_model']['revision']} ({metrics['asr_model']['device']}, {metrics['asr_model']['compute_type']})",
            f"- Persian read-speech clips: {metrics['sample_count']}",
            f"- Qwen WER / CER: {metrics['wer']:.6f} / {metrics['cer']:.6f}",
            f"- Alignment model: {metrics['alignment_model']['id']}@{metrics['alignment_model']['revision']} (WhisperX {metrics['alignment_model']['whisperx_version']}, {metrics['alignment_model']['model_dtype']}, batch {metrics['alignment_model']['batch_size']})",
            f"- Word alignment coverage: {metrics['alignment_coverage']:.6f}",
            f"- Aligned / failed clips: {metrics['aligned_clip_count']} / {metrics['failed_clip_count']}",
            f"- Unaligned words: {metrics['unaligned_word_count']}",
            f"- Timestamp validation failures / missing word timestamps: {metrics['timestamp_validation_failure_count']} / {metrics['missing_word_timestamp_count']}",
            f"- Diarization: {metrics['diarization_status']}",
        ])
    if read["failure_summary"]:
        failure = read["failure_summary"]
        lid_failures = ", ".join(f"{key}={value}" for key, value in sorted(failure["language_id_failures"].items()))
        transcription_failures = ", ".join(f"{key}={value}" for key, value in sorted(failure["transcription_failures"].items()))
        lines.extend([
            f"- Accepted / requested Persian clips: {failure['sample_count']} / {failure['requested_sample_count']}",
            f"- Selected / rejected clips: {failure['selected_sample_count']} / {failure['rejected_sample_count']}",
            f"- Candidate rows scanned: {failure['candidate_rows_scanned']} / {failure['candidate_scan_limit']}",
            f"- Duration rejects / probe failures / shortfall: {failure['duration_rejected_count']} / {failure['duration_probe_failures']} / {failure['duration_shortfall_count']}",
            f"- LID rejection categories: {lid_failures}",
            f"- Transcription failure categories: {transcription_failures}",
            f"- Manifest digest available: {'yes' if failure['manifest_sha256_present'] else 'no'}",
            "- WER / CER: not reported because the exact 50-clip ASR and same-manifest alignment gate did not pass",
        ])
    if synthetic["metrics"]:
        metrics = synthetic["metrics"]
        lines.extend([
            f"- Synthetic conversations / overlaps: {metrics['conversation_count']} / {metrics['overlap_count']}",
            f"- Mean synthetic overlap: {metrics['mean_overlap_seconds']:.3f}s",
            "- Generated audio persisted/uploaded: no",
        ])
    lines.extend(["", "**Evidence boundary:** not natural conversational audio; no medical-readiness or production-quality claim."])
    lines.extend(["", "### Disclosures", *[f"- {warning}" for warning in report["warnings"]]])
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--read-speech-status", required=True)
    parser.add_argument("--synthetic-status", required=True)
    parser.add_argument("--read-speech-dir", type=Path, required=True)
    parser.add_argument("--synthetic-dir", type=Path, required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--commit-sha", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--markdown", type=Path, default=DEFAULT_MARKDOWN)
    args = parser.parse_args()

    def load(directory: Path, name: str) -> dict[str, Any] | None:
        path = directory / name
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    report = build_report(
        read_speech_job_status=args.read_speech_status,
        synthetic_job_status=args.synthetic_status,
        qwen_report=load(args.read_speech_dir, "qwen3_asr_persian.json"),
        alignment_report=load(args.read_speech_dir, "alignment_cv.json"),
        speaker_report=load(args.read_speech_dir, "speaker_segments.json"),
        overlap_manifest=load(args.synthetic_dir, "overlap_manifest.json"),
        archive_report=load(args.read_speech_dir, "common_voice_archive.json"),
        run_id=args.run_id,
        commit_sha=args.commit_sha,
        run_url=args.run_url,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.markdown.parent.mkdir(parents=True, exist_ok=True)
    args.markdown.write_text(render_markdown(report), encoding="utf-8")
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with Path(github_output).open("a", encoding="utf-8") as stream:
            stream.write(f"group_status={report['status']}\n")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

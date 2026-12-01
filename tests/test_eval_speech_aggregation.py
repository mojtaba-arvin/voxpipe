from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from jsonschema import Draft202012Validator

from eval.issue47.aggregate_speech import build_report, render_markdown


def archive_report():
    return {
        "schema_version": 1, "status": "downloaded",
        "dataset_id": "cmu5xazgy00finq074vaqo1b3",
        "dataset_name": "Common Voice Scripted Speech 27.0 - Persian",
        "dataset_version": "cv-corpus-27.0-2026-09-11",
        "release_date": "2026-09-17", "locale": "fa", "task": "ASR",
        "license": "CC0-1.0", "source_kind": "scripted_read_speech",
        "source_url": "https://mozilladatacollective.com/datasets/cmu5xazgy00finq074vaqo1b3",
        "recorded_hours": 431.44, "validated_hours": 373.15, "clip_count": 395173,
        "speaker_count": 4668, "dataset_archive_size_bytes": 11236660956,
        "dataset_archive_checksum": "f71fd362846433376b529d3f2ce4258a4075d9da8fe2b0f4b12465c12672a65d",
        "downloaded_at": "2026-11-26T14:00:00Z", "sdk_version": "0.8.1",
        "archive_name": "common-voice-scripted-speech-27-0-persia-9d86e98b.tar.gz",
        "archive_size_bytes": 11236660956, "archive_sha256": "f71fd362846433376b529d3f2ce4258a4075d9da8fe2b0f4b12465c12672a65d",
        "audio_file_count": 395173,
        "metadata_file_count": 10, "download_seconds": 360.0,
        "warnings": ["full archive downloaded; 50 clips selected for evaluation"],
    }


def qwen_report():
    return {
        "schema_version": 1, "status": "passed", "manifest_id": "a" * 64, "manifest_sha256": "b" * 64,
        "dataset_id": "cmu5xazgy00finq074vaqo1b3", "dataset_version": "cv-corpus-27.0-2026-09-11",
        "source_kind": "scripted_read_speech", "locale": "fa", "task": "ASR", "license": "CC0-1.0",
        "model_id": "Qwen/Qwen3-ASR-0.6B-hf", "model_revision": "40946090cac63fc01d723a83174e16515073d7c0",
        "model_license": "Apache-2.0", "device": "cpu", "compute_type": "float32",
        "sample_count": 50, "audio_duration_seconds": 10.0, "inference_seconds": 20.0,
        "real_time_factor": 2.0, "word_errors": 1, "character_errors": 2,
        "reference_words": 100, "reference_characters": 500, "wer": 0.01, "cer": 0.004,
        "peak_rss_bytes": 1000000, "torch_version": "2.13.0+cpu", "transformers_version": "5.20.1",
        "python_version": "3.13", "transcript_text_uploaded": False, "audio_uploaded": False,
        "speaker_ids_used": False, "warnings": ["read speech only"],
        "language_id_model_id": "speechbrain/lang-id-voxlingua107-ecapa",
        "language_id_model_revision": "0253049ae131d6a4be1c4f0d8b0ff483a0f8c8e9",
        "language_id_model_license": "Apache-2.0",
        "language_id_confidence_threshold": 0.5,
        "language_id_failures": {"arabic": 0, "low_confidence": 0, "out_of_inventory": 0, "classification_error": 0, "other_or_undetermined": 0},
        "language_id_predicted_label_counts": {"fa": 50},
        "language_strategy": "independent_voxlingua107_gate_then_forced_persian",
        "requested_sample_count": 50, "selected_sample_count": 50,
        "selection_shortfall_count": 0, "candidate_scan_limit": 100,
        "candidate_rows_scanned": 52, "duration_rejected_count": 2,
        "duration_probe_failures": 0,
        "selection_policy": "first_requested_lid_accepted_fa_within_bounded_duration_validated_tsv_candidate_scan",
        "min_audio_duration_seconds": 1.0, "rejected_sample_count": 0,
        "transcription_failures": {"empty_output": 0, "unexpected_language": 0, "inference_error": 0},
        "language_id_supported_languages": ["ar", "fa"],
        "language_id_threshold_calibration": {
            "dataset_id": "google/fleurs",
            "dataset_revision": "6989e5bd2dc37546a93ae5d857bc04325e6a3738",
            "validation_run_id": 46145923356,
            "min_selective_accuracy": 0.99,
            "min_coverage": 0.5,
            "minimum_confidence_floor": 0.5, "selected_threshold": 0.5,
            "dataset_license": "CC-BY-4.0",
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
        "forced_language": "Persian", "max_new_tokens": 256, "do_sample": False,
        "batch_size": 1, "language_id_sample_rate": 16000,
        "speechbrain_version": "1.1.2", "torchaudio_version": "2.11.0+cpu",
        "huggingface_hub_version": "1.31.0"
    }


def alignment_report():
    return {
        "schema_version": 1, "status": "completed", "manifest_id": "a" * 64, "manifest_sha256": "b" * 64,
        "model_id": "jonatasgrosman/wav2vec2-large-xlsr-53-persian",
        "model_revision": "234714078a1398a9db88194c5a40fefe6f376dc1",
        "model_license": "Apache-2.0", "whisperx_version": "3.8.6",
        "python_version": "3.13", "torch_version": "2.13.0+cpu", "torchaudio_version": "2.11.1+cpu",
        "device": "cpu", "model_dtype": "float32", "sample_rate": 16000, "batch_size": 1,
        "clip_count": 50, "aligned_clip_count": 50, "failed_clip_count": 0,
        "word_count": 100, "aligned_word_count": 100, "unaligned_word_count": 0,
        "timestamp_validation_failure_count": 0, "missing_word_timestamp_count": 0,
        "alignment_coverage": 1.0,
        "alignment_intermediate_uploaded": False, "audio_uploaded": False,
        "transcript_text_uploaded": False, "speaker_ids_used": False,
        "diarization_status": "not_evaluated_read_speech", "speaker_segment_count": 0,
        "warnings": ["read speech only"]
    }


def overlap_manifest():
    return {
        "schema_version": 1, "status": "passed", "source_kind": "synthetic_template", "seed": 20261125,
        "conversation_count": 50, "overlap_count": 50, "sample_rate": 22050,
        "leading_silence_seconds": 0.25, "background_noise_snr_db": 30.0,
        "noise_seed_policy": "base_seed_plus_conversation_index",
        "tts_runtime": "sherpa-onnx", "tts_runtime_version": "1.13.8",
        "tts_runtime_license": "Apache-2.0",
        "voice_models": {"customer":"fa_IR-amir-medium-int8","agent":"fa_IR-ganji-medium-int8"},
        "voice_model_license": "CC0-1.0",
        "voice_asset_sha256": {"customer":"b79dbf0b6b9629a36fd541bfda83817ec12e2697557d87b918638445971eac46","agent":"2ae4658c3a69ef4f92e09d0014f4af31ca6c95e9ae417de3c34544b5e3a98120"},
        "voice_asset_download_bytes": {"customer":100,"agent":100},
        "mean_overlap_seconds": 0.5, "total_mixed_audio_seconds": 10.0,
        "annotation_file": "overlap_annotations.jsonl", "annotation_sha256": "a"*64,
        "audio_files_generated": 50, "audio_files_persisted": False,
        "audio_artifact_uploaded": False, "transcript_text_uploaded": False, "warnings":["synthetic"]
    }


class SpeechAggregateTests(unittest.TestCase):
    def test_v1_qwen_schema_keeps_new_strata_optional_for_legacy_reports(self) -> None:
        schema = json.loads(
            (Path(__file__).resolve().parents[1] / "eval" / "issue47" / "qwen3_asr_persian.schema.json").read_text(encoding="utf-8")
        )
        self.assertNotIn("reference_length_buckets", schema["required"])
        self.assertNotIn("language_id_confidence_bands", schema["required"])
        Draft202012Validator(schema).validate(qwen_report())

    def test_complete_read_and_synthetic_branches_are_required_for_success(self) -> None:
        report = build_report(
            read_speech_job_status="success", synthetic_job_status="success",
            qwen_report=qwen_report(), alignment_report=alignment_report(),
            speaker_report={"schema_version":1,"diarization_status":"not_evaluated_read_speech","speaker_segments":[]},
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            archive_report=archive_report(),
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "success", report["warnings"])
        self.assertEqual(report["read_speech"]["metrics"]["wer"], 0.01)
        self.assertEqual(report["read_speech"]["metrics"]["alignment_coverage"], 1.0)
        self.assertEqual(report["read_speech"]["metrics"]["unaligned_word_count"], 0)
        self.assertEqual(report["read_speech"]["metrics"]["timestamp_validation_failure_count"], 0)
        self.assertEqual(report["read_speech"]["metrics"]["missing_word_timestamp_count"], 0)
        self.assertEqual(report["synthetic_overlap"]["metrics"]["overlap_count"], 50)
        self.assertFalse(report["natural_conversation_evidence"])

    def test_skipped_and_partial_branches_never_become_success(self) -> None:
        report = build_report(
            read_speech_job_status="skipped", synthetic_job_status="success",
            qwen_report=None, alignment_report=None, speaker_report=None,
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["read_speech"]["status"], "skipped")

    def test_failed_qwen_run_preserves_only_aggregate_failure_counts(self) -> None:
        qwen = qwen_report()
        qwen.update({
            "status": "failed",
            "sample_count": 32,
            "selected_sample_count": 32,
            "selection_shortfall_count": 18,
            "rejected_sample_count": 18,
            "manifest_sha256": None,
            "word_errors": None,
            "character_errors": None,
            "reference_words": None,
            "reference_characters": None,
            "wer": None,
            "cer": None,
            "language_id_failures": {
                "arabic": 0,
                "low_confidence": 0,
                "out_of_inventory": 18,
                "classification_error": 0,
                "other_or_undetermined": 0,
            },
            "language_id_predicted_label_counts": {"fa": 32, "en": 18},
        })
        report = build_report(
            read_speech_job_status="failure", synthetic_job_status="success",
            qwen_report=qwen, alignment_report=None, speaker_report=None,
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            archive_report=archive_report(),
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "failure")
        self.assertIsNone(report["read_speech"]["metrics"])
        failure = report["read_speech"]["failure_summary"]
        self.assertIsNotNone(failure, report["warnings"])
        self.assertEqual(failure["sample_count"], 32)
        self.assertEqual(failure["requested_sample_count"], 50)
        self.assertEqual(failure["rejected_sample_count"], 18)
        self.assertEqual(failure["language_id_failures"]["out_of_inventory"], 18)
        self.assertIsNone(failure["wer"])
        self.assertIsNone(failure["cer"])
        markdown = render_markdown(report)
        self.assertIn("32 / 50", markdown)
        self.assertIn("out_of_inventory=18", markdown)
        self.assertIn("WER / CER: not reported", markdown)

    def test_failed_qwen_diagnostics_reject_archive_provenance_mismatch(self) -> None:
        qwen = qwen_report()
        archive = archive_report()
        archive["dataset_version"] = "unexpected-release"
        report = build_report(
            read_speech_job_status="failure", synthetic_job_status="success",
            qwen_report=qwen, alignment_report=None, speaker_report=None,
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            archive_report=archive,
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertIsNone(report["read_speech"]["failure_summary"])
        self.assertTrue(any("Qwen failure diagnostics were rejected" in warning for warning in report["warnings"]))

    def test_full_archive_provenance_mismatch_rejects_read_speech(self) -> None:
        qwen = qwen_report()
        qwen["dataset_version"] = "unexpected-release"
        with patch("eval.issue47.aggregate_speech._validate_document"):
            report = build_report(
                read_speech_job_status="success", synthetic_job_status="success",
                qwen_report=qwen, alignment_report=alignment_report(),
                speaker_report={"schema_version":1,"diarization_status":"not_evaluated_read_speech","speaker_segments":[]},
                overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
                archive_report=archive_report(),
                run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
            )
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["read_speech"]["status"], "failure")
        self.assertTrue(any("dataset provenance mismatch" in warning for warning in report["warnings"]))

    def test_asr_and_alignment_manifest_mismatch_is_rejected(self) -> None:
        alignment = alignment_report()
        alignment["manifest_id"] = "b" * 64
        report = build_report(
            read_speech_job_status="success", synthetic_job_status="success",
            qwen_report=qwen_report(), alignment_report=alignment,
            speaker_report={"schema_version":1,"diarization_status":"not_evaluated_read_speech","speaker_segments":[]},
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            archive_report=archive_report(),
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "failure")
        self.assertTrue(any("same exact sample manifest" in warning for warning in report["warnings"]))

    def test_asr_and_alignment_manifest_digest_mismatch_is_rejected(self) -> None:
        alignment = alignment_report()
        alignment["manifest_sha256"] = "c" * 64
        report = build_report(
            read_speech_job_status="success", synthetic_job_status="success",
            qwen_report=qwen_report(), alignment_report=alignment,
            speaker_report={"schema_version":1,"diarization_status":"not_evaluated_read_speech","speaker_segments":[]},
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            archive_report=archive_report(),
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "failure")
        self.assertTrue(any("manifest content digests do not match" in warning for warning in report["warnings"]))

    def test_asr_alignment_clip_count_mismatch_rejects_metrics(self) -> None:
        alignment = alignment_report()
        alignment["clip_count"] = 49
        alignment["aligned_clip_count"] = 49
        report = build_report(
            read_speech_job_status="success", synthetic_job_status="success",
            qwen_report=qwen_report(), alignment_report=alignment,
            speaker_report={"schema_version":1,"diarization_status":"not_evaluated_read_speech","speaker_segments":[]},
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            archive_report=archive_report(),
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "failure")
        self.assertIsNone(report["read_speech"]["metrics"])

    def test_alignment_partial_is_rejected_as_complete_group(self) -> None:
        alignment = alignment_report()
        alignment["status"] = "partial"
        report = build_report(
            read_speech_job_status="success", synthetic_job_status="success",
            qwen_report=qwen_report(), alignment_report=alignment,
            speaker_report={"schema_version":1,"diarization_status":"not_evaluated_read_speech","speaker_segments":[]},
            overlap_manifest=overlap_manifest(), run_id=123, commit_sha="a"*40,
            run_url="https://github.com/mojtaba-arvin/voxpipe/actions/runs/123",
        )
        self.assertEqual(report["status"], "failure")
        self.assertEqual(report["read_speech"]["status"], "failure")


if __name__ == "__main__":
    unittest.main()

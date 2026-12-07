from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts.run_local_asr_evaluation import EvaluationError, main, run_local_evaluation
from voxpipe.speech.contracts import TranscriptionError, TranscriptionErrorCode
from voxpipe.speech.faster_whisper import FasterWhisperAdapter


class FakeModel:
    def __init__(self, *, failure: bool = False) -> None:
        self.failure = failure

    def transcribe(self, audio_path, **kwargs):
        if self.failure:
            raise RuntimeError("private path and transcript must not escape")
        return (
            iter([SimpleNamespace(start=0.0, end=0.9, text="سلام دنیا", words=[])]),
            SimpleNamespace(language="fa"),
        )


class ProviderFailure:
    provider_name = "fake-local"

    def transcribe(self, request):
        raise TranscriptionError(
            TranscriptionErrorCode.PROVIDER_UNAVAILABLE,
            provider=self.provider_name,
            retryable=False,
        )


class LocalAsrEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / "corpus"
        (self.root / "audio").mkdir(parents=True)
        (self.root / "references").mkdir()
        self.audio = b"synthetic audio fixture bytes"
        self.reference = "سلام دنیا"
        (self.root / "audio" / "sample.wav").write_bytes(self.audio)
        (self.root / "references" / "sample.txt").write_text(self.reference, encoding="utf-8")
        self.manifest_path = self.base / "manifest.json"
        self.map_path = self.base / "resource-map.json"
        self.output = self.base / "private-results"
        self._write_inputs()

    def _write_inputs(self, *, task="asr", split="test", map_items=None):
        manifest = {
            "schema_version": "1.0.0",
            "task": task,
            "dataset_id": "synthetic-local-fixture",
            "dataset_revision": "a" * 40,
            "config": "fa_ir",
            "split": split,
            "license": "CC0-1.0",
            "attribution": "Synthetic fixture only",
            "consent_basis": "public-dataset-license",
            "source_file_sha256": "d" * 64,
            "generated_at": "2026-12-07T00:00:00+00:00",
            "items": [
                {
                    "sample_id": "sample-001",
                    "audio_sha256": hashlib.sha256(self.audio).hexdigest(),
                    "reference_sha256": hashlib.sha256(self.reference.encode("utf-8")).hexdigest(),
                    "language": "fa-IR",
                    "duration_ms": 1000,
                    "speaker_id": None,
                    "session_id": None,
                }
            ],
        }
        manifest_raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        self.manifest_path.write_bytes(manifest_raw)
        entries = map_items if map_items is not None else [
            {
                "sample_id": "sample-001",
                "audio_path": "audio/sample.wav",
                "reference_path": "references/sample.txt",
            }
        ]
        resource_map = {
            "schema_version": "1.0.0",
            "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
            "items": entries,
        }
        self.map_path.write_text(json.dumps(resource_map), encoding="utf-8")

    def _run(self, *, adapter=None, split="test"):
        return run_local_evaluation(
            corpus_root=self.root,
            manifest_path=self.manifest_path,
            resource_map_path=self.map_path,
            split=split,
            output_dir=self.output,
            adapter=adapter or FasterWhisperAdapter(model=FakeModel()),
            model_id="faster-whisper-small",
            model_revision="b" * 40,
            device="cpu",
            compute_type="int8",
            beam_size=5,
            vad_filter=True,
        )

    def test_successful_local_evaluation_reuses_adapter_and_scorer_privately(self):
        summary = self._run()
        private_path = self.output / "results.private.jsonl"
        private_rows = [json.loads(line) for line in private_path.read_text(encoding="utf-8").splitlines()]
        summary_text = (self.output / "summary.json").read_text(encoding="utf-8")

        self.assertEqual(summary["metrics"]["files"], 1)
        self.assertEqual(summary["metrics"]["raw"]["wer"], 0.0)
        self.assertEqual(summary["model"]["provider"], "faster-whisper")
        self.assertEqual(summary["reference_claim"], "user-provided reference; not independently adjudicated human gold")
        self.assertIn("سلام دنیا", private_rows[0]["reference"])
        self.assertIn("سلام دنیا", private_rows[0]["hypothesis"])
        self.assertNotIn("سلام دنیا", summary_text)
        self.assertNotIn(str(self.root), summary_text)
        self.assertEqual(os.stat(self.output).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(private_path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.output / "summary.json").st_mode & 0o777, 0o600)

    def test_cli_forces_local_files_only_and_prints_only_aggregate_summary(self):
        model_path = self.base / "model"
        model_path.mkdir()
        options = {}

        def factory(**kwargs):
            options.update(kwargs)
            return FasterWhisperAdapter(model=FakeModel(), **kwargs)

        args = [
            "--corpus-root", str(self.root),
            "--manifest", str(self.manifest_path),
            "--resource-map", str(self.map_path),
            "--split", "test",
            "--model-path", str(model_path),
            "--model-id", "faster-whisper-small",
            "--model-revision", "b" * 40,
            "--output-dir", str(self.output),
        ]
        stdout = StringIO()
        with patch("sys.stdout", stdout):
            result = main(args, adapter_factory=factory)
        self.assertEqual(result, 0)
        self.assertTrue(options["local_files_only"])
        self.assertNotIn("سلام دنیا", stdout.getvalue())
        self.assertNotIn(str(self.root), stdout.getvalue())

    def test_rejects_path_traversal_before_provider_invocation(self):
        self._write_inputs(
            map_items=[
                {
                    "sample_id": "sample-001",
                    "audio_path": "../outside.wav",
                    "reference_path": "references/sample.txt",
                }
            ]
        )
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "RESOURCE_PATH_INVALID")
        self.assertFalse(self.output.exists())

    def test_rejects_symlink_escape_before_provider_invocation(self):
        outside = self.base / "outside.wav"
        outside.write_bytes(self.audio)
        (self.root / "audio" / "escape.wav").symlink_to(outside)
        self._write_inputs(
            map_items=[
                {
                    "sample_id": "sample-001",
                    "audio_path": "audio/escape.wav",
                    "reference_path": "references/sample.txt",
                }
            ]
        )
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "RESOURCE_PATH_INVALID")
        self.assertFalse(self.output.exists())

    def test_rejects_mismatched_audio_and_reference_hashes(self):
        (self.root / "audio" / "sample.wav").write_bytes(b"changed audio")
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "AUDIO_HASH_MISMATCH")

        (self.root / "audio" / "sample.wav").write_bytes(self.audio)
        (self.root / "references" / "sample.txt").write_text("different", encoding="utf-8")
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "REFERENCE_HASH_MISMATCH")

    def test_rejects_duplicate_ids_and_incomplete_resource_maps(self):
        duplicate = [
            {
                "sample_id": "sample-001",
                "audio_path": "audio/sample.wav",
                "reference_path": "references/sample.txt",
            },
            {
                "sample_id": "sample-001",
                "audio_path": "audio/other.wav",
                "reference_path": "references/other.txt",
            },
        ]
        self._write_inputs(map_items=duplicate)
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "DUPLICATE_SAMPLE_ID")

        self._write_inputs(map_items=[])
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "RESOURCE_MAP_INVALID")

    def test_rejects_missing_references_unsupported_task_and_split_mismatch(self):
        (self.root / "references" / "sample.txt").unlink()
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "RESOURCE_MISSING")

        (self.root / "references" / "sample.txt").write_text(self.reference, encoding="utf-8")
        self._write_inputs(task="vad")
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "UNSUPPORTED_TASK")

        self._write_inputs()
        with self.assertRaises(EvaluationError) as caught:
            self._run(split="train")
        self.assertEqual(caught.exception.code, "SPLIT_MISMATCH")

    def test_rejects_excessive_per_item_and_total_audio_duration(self):
        self._write_inputs()
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["items"][0]["duration_ms"] = 4 * 60 * 60 * 1000 + 1
        raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        self.manifest_path.write_bytes(raw)
        resource_map = json.loads(self.map_path.read_text(encoding="utf-8"))
        resource_map["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
        self.map_path.write_text(json.dumps(resource_map), encoding="utf-8")
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "ITEM_DURATION_LIMIT_EXCEEDED")

    def test_invalid_audio_and_provider_failures_are_content_free(self):
        broken_model = FasterWhisperAdapter(model=FakeModel(failure=True))
        with self.assertRaises(EvaluationError) as caught:
            self._run(adapter=broken_model)
        self.assertEqual(caught.exception.code, "STT_PROVIDER_FAILED")
        self.assertFalse(self.output.exists())

        with self.assertRaises(EvaluationError) as caught:
            self._run(adapter=ProviderFailure())
        self.assertEqual(caught.exception.code, "STT_PROVIDER_FAILED")
        self.assertFalse(self.output.exists())

    def test_rejects_empty_corpus_duplicate_manifest_ids_and_map_binding_mismatch(self):
        self._write_inputs()
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["items"] = []
        raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        self.manifest_path.write_bytes(raw)
        self.map_path.write_text(
            json.dumps({"schema_version": "1.0.0", "manifest_sha256": hashlib.sha256(raw).hexdigest(), "items": []}),
            encoding="utf-8",
        )
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "MANIFEST_INVALID")

        self._write_inputs()
        manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        manifest["items"].append(dict(manifest["items"][0]))
        raw = json.dumps(manifest, ensure_ascii=False).encode("utf-8")
        self.manifest_path.write_bytes(raw)
        resource_map = json.loads(self.map_path.read_text(encoding="utf-8"))
        resource_map["manifest_sha256"] = hashlib.sha256(raw).hexdigest()
        self.map_path.write_text(json.dumps(resource_map), encoding="utf-8")
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "MANIFEST_INVALID")

        self._write_inputs(map_items=[])
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "RESOURCE_MAP_INVALID")

        self._write_inputs()
        self._write_inputs()
        self.output.mkdir()
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "OUTPUT_PATH_UNAVAILABLE")
        self.output.rmdir()

        resource_map = json.loads(self.map_path.read_text(encoding="utf-8"))
        resource_map["manifest_sha256"] = "0" * 64
        self.map_path.write_text(json.dumps(resource_map), encoding="utf-8")
        with self.assertRaises(EvaluationError) as caught:
            self._run()
        self.assertEqual(caught.exception.code, "MANIFEST_DIGEST_MISMATCH")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


PACK = load_module("export_fleurs_human_gold_pack", ROOT / "scripts" / "export_fleurs_human_gold_pack.py")
SCORER = load_module("score_fleurs_human_gold", ROOT / "scripts" / "score_fleurs_human_gold.py")


class FleursHumanGoldScoringTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.clip_ids = [f"fa-{index:012x}" for index in range(50)]
        self.audio = {
            clip_id: f"synthetic-audio-{index}".encode("utf-8")
            for index, clip_id in enumerate(self.clip_ids)
        }
        self.pack_index, self.pack_a, self.pack_b = self._make_packs()
        self.annotator_a = self.root / "annotator-a.csv"
        self.annotator_b = self.root / "annotator-b.csv"
        self.adjudication = self.root / "adjudication.csv"
        self.attestations = self.root / "attestations.json"
        self.model_hypotheses = self.root / "model-hypotheses.csv"
        self._write_annotations(self.annotator_a, "سلام دنیا")
        self._write_annotations(self.annotator_b, "سلام جهان", changed_index=0)
        self._write_annotations(self.adjudication, "سلام دنیا")
        self.attestations.write_text(json.dumps({
            "annotator_a": {"independent": True, "no_asr_or_llm_assistance": True},
            "annotator_b": {"independent": True, "no_asr_or_llm_assistance": True},
            "adjudicator": {"independent": True},
        }), encoding="utf-8")
        self._write_model_hypotheses()

    def tearDown(self):
        self.temporary.cleanup()

    def _make_packs(self):
        dataset = {
            "id": "google/fleurs",
            "revision": PACK.REVISION,
            "config": "fa_ir",
            "split": "test",
            "license": "CC-BY-4.0",
            "source_parquet_sha256": PACK.CONFIGS["fa_ir"]["sha256"],
            "attribution": "FLEURS CC BY 4.0",
        }
        clips = [
            {
                "clip_id": clip_id,
                "audio_file": f"audio/{clip_id}.wav",
                "audio_sha256": hashlib.sha256(self.audio[clip_id]).hexdigest(),
                "sample_rate": 16000,
                "channels": 1,
                "duration_ms": 20,
            }
            for clip_id in self.clip_ids
        ]
        manifests = []
        pack_paths = []
        for pack_id, ordered in (
            ("assignment-a", clips),
            ("assignment-b", list(reversed(clips))),
        ):
            manifest = {
                "schema_version": 1,
                "pack_id": pack_id,
                "dataset": dataset,
                "selection_seed": "voxpipe-issue-279-v1",
                "selection_algorithm": "sha256-sort-v1",
                "sample_count": 50,
                "clips": ordered,
            }
            manifests.append(manifest)
            path = self.root / f"fleurs-fa-ir-{pack_id}.zip"
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest))
                archive.writestr("ATTRIBUTION.txt", "FLEURS CC BY 4.0 https://creativecommons.org/licenses/by/4.0/")
                archive.writestr("ANNOTATION_GUIDE.md", "synthetic test guide")
                template = io.StringIO(newline="")
                writer = csv.writer(template)
                writer.writerow(("clip_id", "transcription", "uncertainty", "notes"))
                for clip in ordered:
                    writer.writerow((clip["clip_id"], "", "", ""))
                archive.writestr("annotations.csv", template.getvalue())
                for clip in ordered:
                    archive.writestr(clip["audio_file"], self.audio[clip["clip_id"]])
            pack_paths.append(path)
        index = {
            "schema_version": 1,
            "dataset_id": "google/fleurs",
            "dataset_revision": PACK.REVISION,
            "config": "fa_ir",
            "split": "test",
            "source_parquet_sha256": PACK.CONFIGS["fa_ir"]["sha256"],
            "sample_count": 50,
            "seed": "voxpipe-issue-279-v1",
            "selection_algorithm": "sha256-sort-v1",
            "packs": [
                {"pack_id": pack_id, "file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "sample_count": 50}
                for pack_id, path in zip(("assignment-a", "assignment-b"), pack_paths)
            ],
            "contains_source_transcripts": False,
            "contains_speaker_ids": False,
        }
        index_path = self.root / "pack-index.json"
        index_path.write_text(json.dumps(index), encoding="utf-8")
        return index_path, pack_paths[0], pack_paths[1]

    def _write_annotations(self, path: Path, prefix: str, changed_index: int | None = None):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("clip_id", "transcription", "uncertainty", "notes"))
            for index, clip_id in enumerate(self.clip_ids):
                text = f"{prefix} {index}"
                if changed_index == index:
                    text = f"درود جهان {index}"
                writer.writerow((clip_id, text, "none", ""))

    def _write_model_hypotheses(self):
        with self.model_hypotheses.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("clip_id", "hypothesis"))
            for index, clip_id in enumerate(self.clip_ids):
                writer.writerow((clip_id, "" if index == 0 else f"سلام دنیا {index}"))

    def _build(self, *, model=True):
        return SCORER.build_report(
            pack_index_path=self.pack_index,
            pack_a_path=self.pack_a,
            pack_b_path=self.pack_b,
            annotator_a_path=self.annotator_a,
            annotator_b_path=self.annotator_b,
            adjudication_path=self.adjudication,
            attestation_path=self.attestations,
            model_hypotheses_path=self.model_hypotheses if model else None,
            model_id="voxpipe-qwen3",
            model_revision="test-revision",
        ) if model else SCORER.build_report(
            pack_index_path=self.pack_index,
            pack_a_path=self.pack_a,
            pack_b_path=self.pack_b,
            annotator_a_path=self.annotator_a,
            annotator_b_path=self.annotator_b,
            adjudication_path=self.adjudication,
            attestation_path=self.attestations,
        )

    def test_builds_aggregate_only_report_and_validates_schema(self):
        report = self._build()
        schema = json.loads(
            (ROOT / "schemas" / "persian-human-gold-report.schema.json").read_text(encoding="utf-8")
        )
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(report)
        self.assertEqual(report["status"], "model_scored")
        self.assertEqual(report["sample_count"], 50)
        self.assertEqual(report["selection_algorithm"], "sha256-sort-v1")
        self.assertEqual(set(report["pack_zip_sha256"]), {"assignment_a", "assignment_b"})
        self.assertEqual(report["model"]["scored_clip_count"], 50)
        self.assertEqual(report["model"]["transcription_failure_count"], 1)
        self.assertEqual(len(report["inter_annotator_a_reference_b_hypothesis"]), 6)
        self.assertEqual(len(report["inter_annotator_b_reference_a_hypothesis"]), 6)
        self.assertEqual(len(report["model"]["metrics"]), 6)
        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("سلام دنیا", serialized)
        self.assertNotIn("سلام جهان", serialized)
        self.assertNotIn("درود جهان", serialized)

    def test_human_gold_report_without_model_hypotheses_is_valid(self):
        report = self._build(model=False)
        schema = json.loads(
            (ROOT / "schemas" / "persian-human-gold-report.schema.json").read_text(encoding="utf-8")
        )
        Draft202012Validator(schema).validate(report)
        self.assertEqual(report["status"], "human_gold_adjudicated")
        self.assertEqual(report["model"]["metrics"], [])
        self.assertIsNone(report["model"]["id"])

    def test_false_independence_attestation_is_rejected(self):
        value = json.loads(self.attestations.read_text(encoding="utf-8"))
        value["annotator_b"]["no_asr_or_llm_assistance"] = False
        self.attestations.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "attestation is incomplete or false"):
            self._build()

    def test_pack_zip_digest_tampering_is_rejected(self):
        self.pack_a.write_bytes(self.pack_a.read_bytes() + b"tampered")
        with self.assertRaisesRegex(ValueError, "ZIP digest"):
            self._build()

    def test_missing_annotation_clip_is_rejected(self):
        self._write_annotations(self.annotator_b, "سلام جهان")
        lines = self.annotator_b.read_text(encoding="utf-8").splitlines()
        self.annotator_b.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "clip coverage mismatch"):
            self._build()


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import struct
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "export_fleurs_human_gold_pack.py"
SPEC = importlib.util.spec_from_file_location("export_fleurs_human_gold_pack", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
PACK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PACK)


class FakeDataset:
    def __init__(self, rows):
        self.rows = rows
        self.cast = None

    def cast_column(self, name, audio_type):
        self.cast = (name, audio_type)
        return self

    def select_columns(self, columns):
        return FakeDataset([{key: row[key] for key in columns} for row in self.rows])

    def __iter__(self):
        return iter(self.rows)


class FakeAudio:
    def __init__(self, decode):
        self.decode = decode


def make_wav() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 320)
    return buffer.getvalue()


def make_float_wav(*, extensible: bool = False, format_tag: int = 3, frames: int = 1600) -> bytes:
    if extensible:
        guid = bytes((format_tag, 0, 0, 0, 0, 0, 16, 0, 128, 0, 0, 170, 0, 56, 155, 113))
        fmt = (
            struct.pack("<HHIIHHH", 0xFFFE, 1, 16000, 64000, 4, 32, 22)
            + struct.pack("<HI", 32, 4)
            + guid
        )
    else:
        fmt = struct.pack("<HHIIHH", format_tag, 1, 16000, 64000, 4, 32)
    data = b"\x00" * (frames * 4)
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    chunks += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


class FleursHumanGoldPackTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {
                "id": index % 2,
                "path": f"audio/fa-ir-{index}.wav",
                "audio": {"bytes": make_wav(), "path": f"private/{index}.wav"},
                "transcription": "PRIVATE_SOURCE_TRANSCRIPT_MUST_NOT_LEAK",
                "raw_transcription": "PRIVATE_RAW_TRANSCRIPT_MUST_NOT_LEAK",
                "gender": 0,
            }
            for index in range(50)
        ]

    def _export(self, output_dir, *, file_hash=None, sample_count=50):
        parquet = output_dir.parent / "fake-fleurs.parquet"
        parquet.write_bytes(b"parquet-fixture")

        def hub_download(**kwargs):
            self.assertEqual(kwargs["repo_id"], "google/fleurs")
            self.assertEqual(kwargs["filename"], "fa_ir/test-00000-of-00001.parquet")
            self.assertEqual(kwargs["repo_type"], "dataset")
            self.assertEqual(kwargs["revision"], PACK.REVISION)
            return parquet

        def dataset_loader(kind, *, data_files, split, streaming):
            self.assertEqual(kind, "parquet")
            self.assertEqual(split, "test")
            self.assertTrue(streaming)
            self.assertEqual(data_files["test"], str(parquet))
            return FakeDataset(self.rows)

        return PACK.export_annotation_packs(
            output_dir,
            sample_count=sample_count,
            hub_download=hub_download,
            dataset_loader=dataset_loader,
            audio_type=FakeAudio,
            file_hasher=file_hash or (lambda path: PACK.CONFIGS["fa_ir"]["sha256"]),
        )

    def test_audio_metadata_accepts_ieee_float_wav_without_reencoding(self):
        self.assertEqual(PACK._audio_metadata(make_float_wav()), (16000, 1, 100))

    def test_audio_metadata_accepts_extensible_ieee_float_wav(self):
        self.assertEqual(PACK._audio_metadata(make_float_wav(extensible=True)), (16000, 1, 100))

    def test_audio_metadata_rejects_unsupported_wav_encoding(self):
        with self.assertRaisesRegex(ValueError, "unsupported FLEURS WAV encoding"):
            PACK._audio_metadata(make_float_wav(format_tag=6))

    def test_exports_two_independent_transcript_blind_packs(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "packs"
            index = self._export(output)
            self.assertEqual(index["sample_count"], 50)
            self.assertEqual(index["selection_algorithm"], "sha256-sort-v1")
            self.assertFalse(index["contains_source_transcripts"])
            self.assertFalse(index["contains_speaker_ids"])
            self.assertEqual(len(index["packs"]), 2)
            schema = json.loads(
                (ROOT / "schemas" / "fleurs-human-gold-pack.schema.json").read_text(encoding="utf-8")
            )
            Draft202012Validator.check_schema(schema)

            clip_sets = []
            for item in index["packs"]:
                archive_path = output / item["file"]
                self.assertEqual(hashlib.sha256(archive_path.read_bytes()).hexdigest(), item["sha256"])
                with zipfile.ZipFile(archive_path) as archive:
                    names = archive.namelist()
                    self.assertIn("manifest.json", names)
                    self.assertIn("ATTRIBUTION.txt", names)
                    self.assertIn(b"Audio is redistributed unchanged", archive.read("ATTRIBUTION.txt"))
                    self.assertIn("ANNOTATION_GUIDE.md", names)
                    self.assertIn("annotations.csv", names)
                    self.assertEqual(sum(name.endswith(".wav") for name in names), 50)
                    joined = b"".join(archive.read(name) for name in names)
                    self.assertNotIn(b"PRIVATE_SOURCE_TRANSCRIPT_MUST_NOT_LEAK", joined)
                    self.assertNotIn(b"PRIVATE_RAW_TRANSCRIPT_MUST_NOT_LEAK", joined)
                    manifest = json.loads(archive.read("manifest.json"))
                    Draft202012Validator(schema).validate(manifest)
                    self.assertNotIn("source_id", manifest)
                    self.assertNotIn("transcription", json.dumps(manifest))
                    for clip in manifest["clips"]:
                        audio_bytes = archive.read(clip["audio_file"])
                        self.assertEqual(hashlib.sha256(audio_bytes).hexdigest(), clip["audio_sha256"])
                    self.assertEqual(manifest["dataset"]["revision"], PACK.REVISION)
                    self.assertEqual(manifest["dataset"]["license"], "CC-BY-4.0")
                    self.assertEqual(manifest["selection_seed"], "voxpipe-issue-279-v1")
                    self.assertEqual(manifest["selection_algorithm"], "sha256-sort-v1")
                    clip_sets.append({clip["clip_id"] for clip in manifest["clips"]})
                    with archive.open("annotations.csv") as stream:
                        rows = list(csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8")))
                    self.assertEqual(len(rows), 50)
                    self.assertTrue(all(row["transcription"] == "" for row in rows))
            self.assertEqual(clip_sets[0], clip_sets[1])

    def test_selection_is_deterministic_for_same_revision_and_seed(self):
        with tempfile.TemporaryDirectory() as temporary:
            first = Path(temporary) / "first"
            second = Path(temporary) / "second"
            first_index = self._export(first)
            second_index = self._export(second)
            self.assertEqual(
                [item["sha256"] for item in first_index["packs"]],
                [item["sha256"] for item in second_index["packs"]],
            )
            manifests = []
            for output in (first, second):
                with zipfile.ZipFile(output / "fleurs-fa-ir-assignment-a.zip") as archive:
                    manifests.append(json.loads(archive.read("manifest.json")))
            self.assertEqual(
                [clip["clip_id"] for clip in manifests[0]["clips"]],
                [clip["clip_id"] for clip in manifests[1]["clips"]],
            )

    def test_duplicate_source_ids_do_not_affect_unique_path_selection(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "packs"
            index = self._export(output)
            self.assertEqual(index["sample_count"], 50)
            self.assertEqual(len({item["sha256"] for item in index["packs"]}), 2)

    def test_duplicate_audio_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "packs"
            self.rows[1]["path"] = self.rows[0]["path"]
            with self.assertRaisesRegex(ValueError, "duplicate audio paths"):
                self._export(output)
            self.assertFalse(output.exists())

    def test_wrong_parquet_digest_is_rejected_before_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "packs"
            with self.assertRaisesRegex(RuntimeError, "SHA-256 mismatch"):
                self._export(output, file_hash=lambda path: "0" * 64)
            self.assertFalse(output.exists())

    def test_fixed_sample_size_and_no_overwrite_are_enforced(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "packs"
            with self.assertRaisesRegex(ValueError, "exactly 50"):
                self._export(output, sample_count=49)
            output.mkdir()
            with self.assertRaises(FileExistsError):
                self._export(output)

    def test_invalid_audio_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "packs"
            self.rows[0]["audio"]["bytes"] = b"not-a-wave"
            with self.assertRaisesRegex(ValueError, "RIFF/RIFX/RF64 WAV file"):
                self._export(output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()

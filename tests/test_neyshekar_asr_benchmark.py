from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_neyshekar_asr_benchmark.py"
SPEC = importlib.util.spec_from_file_location("run_neyshekar_asr_benchmark", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
BENCHMARK = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BENCHMARK)


class FakeWaveform:
    ndim = 1
    size = 16000


class FakeNumpy:
    float32 = object()

    @staticmethod
    def asarray(values, dtype=None):
        return values


class FakeSoundFile:
    sample_rate = 16000
    failure = False

    @classmethod
    def read(cls, stream, dtype, always_2d):
        if cls.failure:
            raise ValueError("private decoder detail")
        return FakeWaveform(), cls.sample_rate


class NeyshekarASRBenchmarkTests(unittest.TestCase):
    def test_dataset_and_model_revisions_are_immutable(self):
        self.assertEqual(BENCHMARK.DATASET_REVISION, "30696ada746a66bb3047c984744b5ecfd60fe4e9")
        self.assertEqual(BENCHMARK.MODEL_REVISION, "536b0662742c02347bc0e980a01041f333bce120")
        self.assertEqual(BENCHMARK.EXPECTED_TEST_ROWS, 2149)
        self.assertEqual(BENCHMARK.EXPECTED_TEST_SPEAKERS, 30)

    def test_split_inventory_accepts_expected_unique_rows_and_speakers(self):
        rows = [
            {"id": 1, "speaker_id": "speaker-a"},
            {"id": 2, "speaker_id": "speaker-b"},
            {"id": 3, "speaker_id": "speaker-a"},
        ]
        summary, speakers = BENCHMARK.validate_split_inventory(
            rows, expected_rows=3, expected_speakers=2
        )
        self.assertEqual(summary, {"rows": 3, "speakers": 2})
        self.assertEqual(speakers, {"speaker-a", "speaker-b"})

    def test_split_inventory_rejects_duplicate_ids_and_missing_identity(self):
        with self.assertRaisesRegex(RuntimeError, "duplicate sample"):
            BENCHMARK.validate_split_inventory(
                [
                    {"id": "same", "speaker_id": "speaker-a"},
                    {"id": "same", "speaker_id": "speaker-b"},
                ],
                expected_rows=2,
                expected_speakers=2,
            )
        with self.assertRaisesRegex(RuntimeError, "missing"):
            BENCHMARK.validate_split_inventory(
                [{"id": "", "speaker_id": "speaker-a"}],
                expected_rows=1,
                expected_speakers=1,
            )

    def test_split_inventory_rejects_row_and_speaker_count_mismatches(self):
        rows = [
            {"id": "1", "speaker_id": "a"},
            {"id": "2", "speaker_id": "b"},
        ]
        with self.assertRaisesRegex(RuntimeError, "row count mismatch"):
            BENCHMARK.validate_split_inventory(
                rows, expected_rows=3, expected_speakers=2
            )
        with self.assertRaisesRegex(RuntimeError, "speaker count mismatch"):
            BENCHMARK.validate_split_inventory(
                rows, expected_rows=2, expected_speakers=3
            )

    def test_audio_decoder_validates_bytes_shape_rate_and_duration(self):
        waveform, duration_ms = BENCHMARK.decode_audio(
            b"audio-fixture",
            1.0,
            soundfile=FakeSoundFile,
            numpy=FakeNumpy,
        )
        self.assertIsInstance(waveform, FakeWaveform)
        self.assertEqual(duration_ms, 1000)

        with self.assertRaisesRegex(RuntimeError, "immutable audio bytes"):
            BENCHMARK.decode_audio(
                b"",
                1.0,
                soundfile=FakeSoundFile,
                numpy=FakeNumpy,
            )

        FakeSoundFile.sample_rate = 8000
        with self.assertRaisesRegex(RuntimeError, "16 kHz"):
            BENCHMARK.decode_audio(
                b"audio-fixture",
                1.0,
                soundfile=FakeSoundFile,
                numpy=FakeNumpy,
            )
        FakeSoundFile.sample_rate = 16000

        with self.assertRaisesRegex(RuntimeError, "duration"):
            BENCHMARK.decode_audio(
                b"audio-fixture",
                2.0,
                soundfile=FakeSoundFile,
                numpy=FakeNumpy,
            )

        FakeSoundFile.failure = True
        with self.assertRaisesRegex(RuntimeError, "cannot be decoded"):
            BENCHMARK.decode_audio(
                b"audio-fixture",
                1.0,
                soundfile=FakeSoundFile,
                numpy=FakeNumpy,
            )
        FakeSoundFile.failure = False

    def test_speaker_disjointness_fails_closed(self):
        BENCHMARK.validate_speaker_disjointness({"a", "b"}, {"c"})
        with self.assertRaisesRegex(RuntimeError, "overlapping speaker"):
            BENCHMARK.validate_speaker_disjointness({"a", "b"}, {"b", "c"})

    def test_split_fingerprint_is_order_independent(self):
        rows = [
            {
                "sample_id": "b",
                "audio_sha256": "b" * 64,
                "reference_sha256": "2" * 64,
                "duration_ms": 2000,
            },
            {
                "sample_id": "a",
                "audio_sha256": "a" * 64,
                "reference_sha256": "1" * 64,
                "duration_ms": 1000,
            },
        ]
        self.assertEqual(
            BENCHMARK.build_split_fingerprint(rows),
            BENCHMARK.build_split_fingerprint(list(reversed(rows))),
        )

    def test_workflow_publishes_only_aggregate_summary(self):
        workflow = (
            SCRIPT.parents[1]
            / ".github"
            / "workflows"
            / "neyshekar-asr-benchmark.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("benchmark-results/neyshekar-v6-asr/summary.json", workflow)
        self.assertNotIn("results.jsonl", workflow)
        self.assertNotIn("audio/", workflow)
        self.assertNotIn("references/", workflow)

    def test_benchmark_does_not_write_per_item_or_transcript_artifacts(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn('"results.jsonl"', source)
        self.assertNotIn('"hypotheses.jsonl"', source)
        self.assertIn('"train_split_downloaded": False', source)
        self.assertIn("No speaker identification is attempted", source)
        self.assertIn('"failed_samples": 0', source)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from eval.issue47.common_voice_archive import (
    DATASET_ID,
    DATASET_NAME,
    DATASET_VERSION,
    RELEASE_DATE,
    RateLimitDeferredError,
    _download_archive_with_retries,
    _inspect_archive,
    _retry_after_seconds,
    _retry_rate_limited,
    build_failure_report,
    build_report,
)


class CommonVoiceFullArchiveTests(unittest.TestCase):
    def _archive(self, path: Path, audio_name: str = "clips/clip.mp3") -> None:
        with tarfile.open(path, "w:gz") as archive:
            audio = b"audio-fixture"
            audio_info = tarfile.TarInfo(audio_name)
            audio_info.size = len(audio)
            archive.addfile(audio_info, io.BytesIO(audio))
            metadata = b"client_id\tpath\tsentence\nfixture\tclip.mp3\t\xd8\xb3\xd9\x84\xd8\xa7\xd9\x85\n"
            metadata_info = tarfile.TarInfo("validated.tsv")
            metadata_info.size = len(metadata)
            archive.addfile(metadata_info, io.BytesIO(metadata))

    def test_inspects_full_archive_without_extracting_audio(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "common-voice.tar.gz"
            self._archive(path)
            size, audio_count, metadata_count = _inspect_archive(path)
            self.assertEqual(size, path.stat().st_size)
            self.assertEqual(audio_count, 1)
            self.assertEqual(metadata_count, 1)

    def test_rejects_archive_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unsafe.tar.gz"
            self._archive(path, "../escape.mp3")
            with self.assertRaisesRegex(ValueError, "unsafe path"):
                _inspect_archive(path)

    def test_retries_explicit_rate_limit_with_bounded_backoff(self) -> None:
        class RateLimitError(Exception):
            pass

        calls = 0
        delays: list[int] = []

        def operation() -> str:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise RateLimitError("publisher throttled request")
            return "metadata"

        result = _retry_rate_limited(operation, attempts=4, sleep=delays.append)
        self.assertEqual(result, "metadata")
        self.assertEqual(calls, 3)
        self.assertEqual(delays, [2, 4])

    def test_archive_download_retries_rate_limit_and_removes_partial_attempt(self) -> None:
        class RateLimitError(Exception):
            pass

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = 0
            delays: list[int] = []

            def download(_dataset_id: str, *, download_directory: str, **kwargs: object) -> str:
                nonlocal calls
                calls += 1
                attempt = Path(download_directory)
                self.assertEqual(kwargs["max_download_attempts"], 1)
                if calls == 1:
                    (attempt / "partial.tar.gz").write_bytes(b"partial")
                    raise RateLimitError("publisher throttled archive transfer")
                archive = attempt / "complete.tar.gz"
                archive.write_bytes(b"complete")
                return str(archive)

            result = _download_archive_with_retries(download, root, sleep=delays.append)
            self.assertEqual(result.read_bytes(), b"complete")
            self.assertEqual(calls, 2)
            self.assertEqual(delays, [2])
            self.assertFalse((root / "attempt-1").exists())
            self.assertTrue((root / "attempt-2").is_dir())

    def test_archive_download_does_not_retry_other_errors_and_cleans_partial(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            calls = 0

            def download(_dataset_id: str, *, download_directory: str, **_kwargs: object) -> str:
                nonlocal calls
                calls += 1
                (Path(download_directory) / "partial.tar.gz").write_bytes(b"partial")
                raise ValueError("invalid publisher response")

            with self.assertRaisesRegex(ValueError, "invalid publisher response"):
                _download_archive_with_retries(download, root, sleep=lambda _delay: None)
            self.assertEqual(calls, 1)
            self.assertFalse((root / "attempt-1").exists())

    def test_does_not_retry_non_rate_limit_errors(self) -> None:
        calls = 0

        def operation() -> None:
            nonlocal calls
            calls += 1
            raise ValueError("invalid dataset metadata")

        with self.assertRaisesRegex(ValueError, "invalid dataset metadata"):
            _retry_rate_limited(operation, attempts=4, sleep=lambda _delay: None)
        self.assertEqual(calls, 1)

    def test_exhausted_rate_limit_retries_raise_original_error(self) -> None:
        class RateLimitError(Exception):
            pass

        calls = 0

        def operation() -> None:
            nonlocal calls
            calls += 1
            raise RateLimitError("still throttled")

        with self.assertRaises(RateLimitDeferredError) as raised:
            _retry_rate_limited(operation, attempts=3, sleep=lambda _delay: None)
        self.assertEqual(raised.exception.attempts_used, 3)
        self.assertIsNone(raised.exception.retry_after_seconds)
        self.assertEqual(calls, 3)

    def test_full_archive_report_records_sha256_and_disclosures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "common-voice.tar.gz"
            self._archive(path)
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            report = build_report(
                archive_name=path.name,
                archive_size_bytes=path.stat().st_size,
                archive_sha256=digest,
                audio_file_count=1,
                metadata_file_count=1,
                download_seconds=1.0,
                dataset_archive_size_bytes=path.stat().st_size,
                dataset_archive_checksum=digest,
            )
            self.assertEqual(report["dataset_id"], DATASET_ID)
            self.assertEqual(report["dataset_name"], DATASET_NAME)
            self.assertEqual(report["dataset_version"], DATASET_VERSION)
            self.assertEqual(report["release_date"], RELEASE_DATE)
            self.assertEqual(report["archive_sha256"], digest)
            self.assertTrue(any("not natural conversation" in item for item in report["warnings"]))

    def test_honors_retry_after_and_defers_wait_beyond_inline_budget(self) -> None:
        class RateLimitError(Exception):
            def __init__(self) -> None:
                self.response = type("Response", (), {"status_code": 429, "headers": {"Retry-After": "86400"}})()

        error = RateLimitError()
        self.assertEqual(_retry_after_seconds(error), 86400)
        calls = 0

        def operation() -> None:
            nonlocal calls
            calls += 1
            raise error

        with self.assertRaises(RateLimitDeferredError) as raised:
            _retry_rate_limited(operation, attempts=5, sleep=lambda _delay: self.fail("must not sleep"), max_inline_wait_seconds=30)
        self.assertEqual(raised.exception.retry_after_seconds, 86400)
        self.assertEqual(raised.exception.attempts_used, 1)
        self.assertEqual(calls, 1)

    def test_defers_long_retry_after_on_final_attempt(self) -> None:
        class RateLimitError(Exception):
            retry_after = 86400

        calls = 0

        def operation() -> None:
            nonlocal calls
            calls += 1
            raise RateLimitError()

        with self.assertRaises(RateLimitDeferredError) as raised:
            _retry_rate_limited(operation, attempts=1, sleep=lambda _delay: self.fail("must not sleep"))
        self.assertEqual(raised.exception.retry_after_seconds, 86400)
        self.assertEqual(raised.exception.attempts_used, 1)
        self.assertEqual(calls, 1)

    def test_retry_after_short_wait_is_honored_exactly(self) -> None:
        class RateLimitError(Exception):
            def __init__(self) -> None:
                self.retry_after = 7

        calls = 0
        delays: list[int] = []

        def operation() -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RateLimitError()
            return "ok"

        self.assertEqual(_retry_rate_limited(operation, sleep=delays.append), "ok")
        self.assertEqual(delays, [7])

    def test_failure_report_records_attempt_count_without_error_text(self) -> None:
        report = build_failure_report(RateLimitDeferredError(86400, 4))
        self.assertEqual(report["attempt_count"], 4)
        self.assertEqual(report["retry_after_seconds"], 86400)
        self.assertNotIn("publisher rate limit requires", json.dumps(report))

    def test_failure_report_is_aggregate_and_never_contains_exception_message(self) -> None:
        class RateLimitError(Exception):
            retry_after = 86400

        error = RateLimitError("secret token and signed URL must never leak")
        report = build_failure_report(error)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["failure_category"], "publisher_rate_limited")
        self.assertEqual(report["retry_after_seconds"], 86400)
        self.assertNotIn("secret", json.dumps(report))


if __name__ == "__main__":
    unittest.main()

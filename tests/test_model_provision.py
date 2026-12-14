from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from voxpipe.speech.model_provision import (
    MODEL_ID,
    MODEL_REVISION,
    prepare_model,
    verify_model,
)


class LocalModelProvisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.expected = {"config.json": 7, "model.bin": 11}

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def downloader(self, **kwargs):
        self.assertEqual(kwargs["repo_id"], MODEL_ID)
        self.assertEqual(kwargs["revision"], MODEL_REVISION)
        self.assertIs(kwargs["token"], False)
        destination = Path(kwargs["local_dir"])
        for name, size in self.expected.items():
            (destination / name).write_bytes((name[0].encode("ascii") * size)[:size])
        return str(destination)

    def test_download_is_revision_pinned_and_manifest_records_sha256(self) -> None:
        manifest = prepare_model(self.root, self.downloader, self.expected)
        self.assertEqual(manifest["model_id"], MODEL_ID)
        self.assertEqual(manifest["revision"], MODEL_REVISION)
        for name in self.expected:
            content = (self.root / "faster-whisper-small" / name).read_bytes()
            self.assertEqual(manifest["files"][name]["sha256"], hashlib.sha256(content).hexdigest())
            self.assertEqual((self.root / "faster-whisper-small" / name).stat().st_mode & 0o777, 0o444)

    def test_verified_model_is_reused_without_network_access(self) -> None:
        first = prepare_model(self.root, self.downloader, self.expected)
        second = prepare_model(
            self.root,
            lambda **_: self.fail("verified local model must not be downloaded again"),
            self.expected,
        )
        self.assertEqual(first, second)
        self.assertEqual(verify_model(self.root / "faster-whisper-small", self.expected), first)

    def test_corrupted_model_is_rejected(self) -> None:
        prepare_model(self.root, self.downloader, self.expected)
        model_file = self.root / "faster-whisper-small" / "model.bin"
        model_file.chmod(0o600)
        model_file.write_bytes(b"X" * self.expected["model.bin"])
        with self.assertRaisesRegex(ValueError, "digest"):
            prepare_model(self.root, self.downloader, self.expected)

    def test_existing_incomplete_model_is_not_silently_replaced(self) -> None:
        target = self.root / "faster-whisper-small"
        target.mkdir()
        (target / "partial.bin").write_bytes(b"partial")
        with self.assertRaisesRegex(ValueError, "manifest"):
            prepare_model(self.root, self.downloader, self.expected)


if __name__ == "__main__":
    unittest.main()

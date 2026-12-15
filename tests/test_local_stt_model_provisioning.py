from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from voxpipe.speech import model_cache


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "prepare_local_stt_model.py"
SPEC = importlib.util.spec_from_file_location("prepare_local_stt_model", SCRIPT_PATH)
MODEL_MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODEL_MODULE)


class LocalSTTModelProvisioningTests(unittest.TestCase):
    def write_model_files(self, target: Path) -> None:
        for name in MODEL_MODULE.REQUIRED_FILES:
            (target / name).write_bytes(b"pinned-model-fixture")

    def test_downloads_exact_public_revision_and_reuses_verified_cache(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            model_cache.REQUIRED_FILE_SIZES,
            {name: 20 for name in MODEL_MODULE.REQUIRED_FILES},
            clear=True,
        ):
            calls = []

            def downloader(**kwargs):
                calls.append(kwargs)
                self.write_model_files(Path(kwargs["local_dir"]))

            with patch.dict(os.environ, {}, clear=True):
                target = MODEL_MODULE.prepare_local_model(temporary, downloader=downloader)
                self.assertEqual(os.environ["HOME"], str(Path(temporary) / ".home"))
                self.assertEqual(os.environ["HF_HOME"], str(Path(temporary) / ".hf-home"))
                self.assertEqual(os.environ["HF_HUB_CACHE"], str(Path(temporary) / ".hf-home" / "hub"))
                self.assertEqual(os.environ["XDG_CACHE_HOME"], str(Path(temporary) / ".cache"))
                self.assertEqual(os.environ["HF_HUB_DISABLE_TELEMETRY"], "1")
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["repo_id"], "Systran/faster-whisper-tiny")
            self.assertEqual(calls[0]["revision"], "d90ca5fe260221311c53c58e660288d3deb8d356")
            self.assertEqual(calls[0]["repo_type"], "model")
            self.assertEqual(set(calls[0]["allow_patterns"]), set(MODEL_MODULE.REQUIRED_FILES))
            self.assertEqual(
                (target / ".voxpipe-model-revision").read_text(encoding="utf-8").strip(),
                MODEL_MODULE.MODEL_REVISION,
            )
            reused = MODEL_MODULE.prepare_local_model(temporary, downloader=downloader)
            self.assertEqual(reused, target)
            self.assertEqual(len(calls), 1)

    def test_incomplete_download_is_removed_and_rejected(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(
            model_cache.REQUIRED_FILE_SIZES,
            {name: 20 for name in MODEL_MODULE.REQUIRED_FILES},
            clear=True,
        ):
            def incomplete_downloader(**kwargs):
                (Path(kwargs["local_dir"]) / "config.json").write_text("{}", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "download is incomplete"):
                MODEL_MODULE.prepare_local_model(temporary, downloader=incomplete_downloader)
            self.assertFalse((Path(temporary) / "faster-whisper-tiny").exists())

    def test_rejects_relative_root_and_symlink_root(self):
        with self.assertRaisesRegex(ValueError, "absolute path"):
            MODEL_MODULE.prepare_local_model("relative-model-cache", downloader=lambda **kwargs: None)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "real-cache"
            target.mkdir()
            link = root / "cache-link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(ValueError):
                MODEL_MODULE.prepare_local_model(link, downloader=lambda **kwargs: None)


if __name__ == "__main__":
    unittest.main()

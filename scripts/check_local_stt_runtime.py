#!/usr/bin/env python3
"""Verify the optional local STT decoder dependency closure without model downloads."""
from __future__ import annotations

import tempfile
import wave
from pathlib import Path

import av
from faster_whisper.audio import decode_audio


EXPECTED_PYAV_VERSION = "18.1.1"


def main() -> None:
    if av.__version__ != EXPECTED_PYAV_VERSION:
        raise SystemExit(
            f"local STT requires PyAV {EXPECTED_PYAV_VERSION}; found {av.__version__}"
        )

    with tempfile.TemporaryDirectory(prefix="voxpipe-stt-decode-") as directory:
        path = Path(directory) / "decoder-smoke.wav"
        with wave.open(str(path), "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(16000)
            target.writeframes(b"\\x00\\x00" * 16000)

        decoded = decode_audio(str(path), sampling_rate=16000)
        if len(decoded) != 16000:
            raise SystemExit(
                f"local STT decoder returned {len(decoded)} samples; expected 16000"
            )

    print(f"local STT decoder smoke passed with PyAV {av.__version__}")


if __name__ == "__main__":
    main()

"""Aggregate-only, reproducible evaluation protocol for speech timing features."""
from __future__ import annotations

import hashlib
import json
import platform
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from voxpipe.speech.assessment import ALGORITHM, ALGORITHM_VERSION, assess_speech_features
from voxpipe.speech.contracts import (
    Transcript, TranscriptProvenance, TranscriptSegment, TranscriptSpeaker, TranscriptWord,
)

ASSET = "10000000-0000-4000-8000-000000000001"
TRANSCRIPT = "10000000-0000-4000-8000-000000000002"
SPEAKER = "10000000-0000-4000-8000-000000000003"
SEGMENT = "10000000-0000-4000-8000-000000000004"


def _transcript(case: str, *, language: str, assigned: bool, aligned: bool, duration_ms: int) -> Transcript:
    now = datetime(2026, 12, 25, tzinfo=timezone.utc)
    if aligned and duration_ms < 1100:
        words = (
            TranscriptWord(50, 100, "one", 0.9),
            TranscriptWord(150, 200, "two", 0.8),
            TranscriptWord(250, 300, "three", 0.7),
        )
    elif aligned:
        words = (
            TranscriptWord(100, 300, "one", 0.9),
            TranscriptWord(500, 700, "two", 0.8),
            TranscriptWord(900, 1100, "three", 0.7),
        )
    else:
        words = ()
    if case == "silence":
        return Transcript(
            transcript_id=TRANSCRIPT, asset_id=ASSET, language=language,
            text="", segments=(), speakers=(),
            provenance=TranscriptProvenance("synthetic-fixture", f"case-{case}", "a" * 64, now),
            created_at=now,
        )
    segment = TranscriptSegment(
        segment_id=SEGMENT,
        start_ms=words[0].start_ms if words else 0,
        end_ms=words[-1].end_ms if words else min(1000, duration_ms),
        text="one two three" if words else "unavailable alignment fixture",
        speaker_id=SPEAKER if assigned else None,
        words=words,
    )
    return Transcript(
        transcript_id=TRANSCRIPT,
        asset_id=ASSET,
        language=language,
        text=segment.text,
        segments=(segment,),
        speakers=(TranscriptSpeaker(SPEAKER),) if assigned else (),
        provenance=TranscriptProvenance("synthetic-fixture", f"case-{case}", "a" * 64, now),
        created_at=now,
    )


def _cases() -> list[dict[str, Any]]:
    definitions = [
        ("baseline_en", "en-US", True, True, 3000, "acceptable"),
        ("short_clip", "en-US", True, True, 500, "acceptable"),
        ("missing_alignment", "en-US", True, False, 3000, "acceptable"),
        ("silence", "en-US", False, False, 3000, "acceptable"),
        ("low_quality_audio_state", "en-US", True, True, 3000, "low"),
        ("unassigned_speaker", "en-US", False, True, 3000, "acceptable"),
        ("undeclared_language_capability", "xx", True, True, 3000, "acceptable"),
    ]
    results = []
    for name, language, assigned, aligned, duration, quality in definitions:
        transcript = _transcript(name, language=language, assigned=assigned, aligned=aligned, duration_ms=duration)
        results.append({
            "name": name,
            "language": language,
            "speaker_assignment": "assigned" if assigned else "unassigned",
            "word_alignment": "present" if aligned else "missing",
            "duration_ms": duration,
            "audio_quality": quality,
            "assessment": assess_speech_features(
                transcript, transcript_revision=1, duration_ms=duration, audio_quality=quality,
            ),
        })
    return results


def evaluate_speech_assessment(*, commit_sha: str = "unspecified") -> dict[str, Any]:
    """Run fixed synthetic cases and return aggregate metrics only."""
    if not isinstance(commit_sha, str) or not commit_sha.strip() or len(commit_sha) > 128:
        raise ValueError("commit_sha must be a non-empty bounded string")
    cases = _cases()
    feature_names = sorted({item["feature"] for case in cases for item in case["assessment"]["features"]})
    summaries: dict[str, Any] = {}
    for name in feature_names:
        observations = [
            feature for case in cases for feature in case["assessment"]["features"]
            if feature["feature"] == name
        ]
        available = [item for item in observations if item["availability"] == "available"]
        numeric = [
            item["value"] for item in available
            if isinstance(item["value"], (int, float)) and not isinstance(item["value"], bool)
        ]
        reasons = Counter(
            item["reason_code"] for item in observations
            if item["availability"] == "unavailable" and item["reason_code"]
        )
        summaries[name] = {
            "sample_count": len(observations),
            "available_count": len(available),
            "unavailable_count": len(observations) - len(available),
            "unavailable_reason_counts": dict(sorted(reasons.items())),
            "numeric_value_summary": (
                {
                    "count": len(numeric),
                    "minimum": min(numeric),
                    "maximum": max(numeric),
                    "mean": round(sum(numeric) / len(numeric), 6),
                } if numeric else None
            ),
        }
    manifest = [
        {key: value for key, value in case.items() if key != "assessment"}
        for case in cases
    ]
    environment = {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "cpu_count": __import__("os").cpu_count(),
    }
    identity = {
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "protocol_version": "1.0.0",
        "commit_sha": commit_sha,
        "manifest": manifest,
        "environment": environment,
    }
    run_id = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": "1.0.0",
        "protocol": "voxpipe.speech-assessment-evaluation",
        "protocol_version": "1.0.0",
        "run_id": run_id,
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "commit_sha": commit_sha,
        "environment": environment,
        "input_manifest": {
            "kind": "synthetic",
            "sample_count": len(manifest),
            "cases": manifest,
            "contains_human_labels": False,
        },
        "feature_metrics": summaries,
        "quality_boundary": {
            "technical_fixture_metrics_only": True,
            "natural_speech_accuracy_claim": False,
            "human_label_metrics": "unavailable",
            "read_speech_generalization": "not_claimed",
        },
        "privacy": {
            "aggregate_only": True,
            "raw_audio_included": False,
            "transcript_text_included": False,
            "source_identifiers_included": False,
        },
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Run aggregate-only synthetic speech assessment evaluation.")
    parser.add_argument("--commit", default="unspecified", help="source commit SHA recorded in the manifest")
    parser.add_argument("--output", required=True, help="path for the machine-readable JSON aggregate")
    args = parser.parse_args(argv)
    result = evaluate_speech_assessment(commit_sha=args.commit)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Conservative, evidence-bound speech timing measurements."""
from __future__ import annotations

from collections import defaultdict
from statistics import median
from typing import Any

from voxpipe.speech.contracts import Transcript, validate_transcript

ALGORITHM = "voxpipe.speech-assessment"
ALGORITHM_VERSION = "1.0.0"


def _union_duration(intervals: list[tuple[int, int]]) -> int:
    if not intervals:
        return 0
    intervals.sort()
    total = 0
    start, end = intervals[0]
    for next_start, next_end in intervals[1:]:
        if next_start <= end:
            end = max(end, next_end)
        else:
            total += end - start
            start, end = next_start, next_end
    return total + end - start


def _percentile_95(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, (95 * len(ordered) + 99) // 100 - 1))
    return ordered[index]


def assess_speech_features(
    transcript: Transcript,
    *,
    transcript_revision: int,
    duration_ms: int,
    audio_quality: str = "unknown",
    min_word_count: int = 3,
    min_duration_ms: int = 1_000,
    min_pause_ms: int = 200,
) -> dict[str, Any]:
    """Return descriptive timing features with explicit evidence and abstention."""
    for name, value in (
        ("transcript_revision", transcript_revision),
        ("duration_ms", duration_ms),
        ("min_word_count", min_word_count),
        ("min_duration_ms", min_duration_ms),
        ("min_pause_ms", min_pause_ms),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    if audio_quality not in {"acceptable", "low", "unknown"}:
        raise ValueError("audio_quality must be acceptable, low, or unknown")
    validate_transcript(transcript, duration_ms=duration_ms)

    words = [(word, segment) for segment in transcript.segments for word in segment.words]
    segment_ids = sorted({segment.segment_id for _, segment in words})
    all_intervals = [(word.start_ms, word.end_ms) for word, _ in words]
    active_ms = _union_duration(all_intervals)
    confidence_values = [word.confidence for word, _ in words if word.confidence is not None]
    confidence_coverage = len(confidence_values) / len(words) if words else 0.0
    confidence = (
        sum(confidence_values) / len(confidence_values)
        if words and len(confidence_values) == len(words)
        else None
    )
    base = {
        "schema_version": "1.0.0",
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "transcript_id": transcript.transcript_id,
        "transcript_revision": transcript_revision,
        "asset_id": transcript.asset_id,
        "language": transcript.language,
        "duration_ms": duration_ms,
        "word_count": len(words),
        "audio_quality": audio_quality,
        "source_segment_ids": segment_ids,
        "confidence": confidence,
        "confidence_coverage": confidence_coverage,
    }

    def feature(name: str, value: float | int | None, unit: str, derivation: str,
                *, available: bool, reason: str | None = None) -> dict[str, Any]:
        return {
            **base,
            "feature": name,
            "value": value if available else None,
            "unit": unit,
            "availability": "available" if available else "unavailable",
            "reason_code": reason,
            "start_ms": 0,
            "end_ms": duration_ms,
            "derivation": derivation,
        }

    enough_words = len(words) >= min_word_count
    long_enough = duration_ms >= min_duration_ms
    acceptable = audio_quality != "low"
    aligned = bool(words)
    rate_available = enough_words and long_enough and acceptable
    rate_reason = (
        "LOW_AUDIO_QUALITY" if not acceptable else
        "SHORT_CLIP" if not long_enough else
        "INSUFFICIENT_WORDS" if not enough_words else None
    )
    speaking_rate = len(words) * 60_000 / duration_ms if rate_available else None
    articulation_available = rate_available and aligned and active_ms > 0
    articulation_rate = len(words) * 60_000 / active_ms if articulation_available else None

    pauses: list[int] = []
    by_speaker: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for word, segment in words:
        if segment.speaker_id is not None:
            by_speaker[segment.speaker_id].append((word.start_ms, word.end_ms))
    for intervals in by_speaker.values():
        intervals.sort()
        for (_, previous_end), (current_start, _) in zip(intervals, intervals[1:]):
            gap = current_start - previous_end
            if gap >= min_pause_ms:
                pauses.append(gap)

    pause_available = articulation_available
    pause_reason = rate_reason or ("WORD_ALIGNMENT_UNAVAILABLE" if not aligned else None)
    pause_features = [
        feature("pause_count", len(pauses), "count",
                f"Count same-speaker inter-word gaps >= {min_pause_ms} ms.",
                available=pause_available, reason=pause_reason),
        feature("pause_duration_median", int(median(pauses)) if pauses else 0, "ms",
                "Median of same-speaker inter-word gaps meeting the minimum threshold.",
                available=pause_available, reason=pause_reason),
        feature("pause_duration_p95", _percentile_95(pauses), "ms",
                "Nearest-rank p95 of same-speaker inter-word gaps meeting the minimum threshold.",
                available=pause_available, reason=pause_reason),
    ]
    features = [
        feature("speaking_rate", round(speaking_rate, 3) if speaking_rate is not None else None,
                "words_per_minute", "Aligned transcript word count divided by full source duration.",
                available=rate_available, reason=rate_reason),
        feature("articulation_rate", round(articulation_rate, 3) if articulation_rate is not None else None,
                "words_per_minute", "Aligned word count divided by the union of word-active intervals.",
                available=articulation_available,
                reason=rate_reason or ("WORD_ALIGNMENT_UNAVAILABLE" if not aligned or active_ms == 0 else None)),
        *pause_features,
        feature("pronunciation_evidence", None, "availability",
                "Requires validated phonetic alignment and a language-specific scoring contract.",
                available=False, reason="PHONETIC_EVIDENCE_UNAVAILABLE"),
    ]
    return {
        "schema_version": "1.0.0",
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "transcript_id": transcript.transcript_id,
        "transcript_revision": transcript_revision,
        "asset_id": transcript.asset_id,
        "language": transcript.language,
        "input_profile": {"duration_ms": duration_ms, "word_count": len(words), "audio_quality": audio_quality},
        "features": features,
    }

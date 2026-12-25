"""Conservative, evidence-bound speech timing measurements."""
from __future__ import annotations

from collections import defaultdict
from statistics import median
from typing import Any

from voxpipe.speech.contracts import Transcript, validate_transcript

ALGORITHM = "voxpipe.speech-assessment"
ALGORITHM_VERSION = "1.2.0"
ENGLISH_FILLERS = {"um", "uh", "erm", "er", "hmm"}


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
    """Return descriptive timing features; unsupported language-specific scores abstain."""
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
        round(sum(confidence_values) / len(confidence_values), 6)
        if words and len(confidence_values) == len(words)
        else None
    )
    provenance = transcript.provenance
    confidence_state = "provider_reported_not_calibrated" if confidence is not None else "unavailable"
    base = {
        "schema_version": "1.0.0",
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "transcript_id": transcript.transcript_id,
        "transcript_revision": transcript_revision,
        "asset_id": transcript.asset_id,
        "language": transcript.language,
        "provider": provenance.provider,
        "model": provenance.model,
        "source_audio_sha256": provenance.audio_sha256,
        "generated_at": provenance.generated_at.isoformat(),
        "duration_ms": duration_ms,
        "word_count": len(words),
        "audio_quality": audio_quality,
        "source_segment_ids": segment_ids,
        "confidence": confidence,
        "confidence_coverage": confidence_coverage,
        "confidence_state": confidence_state,
    }
    configuration = {
        "min_word_count": min_word_count,
        "min_duration_ms": min_duration_ms,
        "min_pause_ms": min_pause_ms,
        "audio_quality_state": audio_quality,
        "english_filler_lexicon_version": "en-filler-v1",
        "repetition_gap_max_ms": 500,
    }

    def feature(
        name: str,
        value: float | int | None,
        unit: str,
        derivation: str,
        normalization: str,
        *,
        available: bool,
        reason: str | None = None,
    ) -> dict[str, Any]:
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
            "normalization": normalization,
            "feature_configuration": configuration,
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
    articulation_reason = (
        "LOW_AUDIO_QUALITY" if not acceptable else
        "SHORT_CLIP" if not long_enough else
        "WORD_ALIGNMENT_UNAVAILABLE" if not aligned else
        "INSUFFICIENT_WORDS" if not enough_words else
        "NO_ACTIVE_INTERVAL" if active_ms <= 0 else None
    )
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

    pause_available = articulation_available and bool(by_speaker)
    pause_reason = (
        "LOW_AUDIO_QUALITY" if not acceptable else
        "SHORT_CLIP" if not long_enough else
        "WORD_ALIGNMENT_UNAVAILABLE" if not aligned else
        "INSUFFICIENT_WORDS" if not enough_words else
        "SPEAKER_UNAVAILABLE" if not by_speaker else
        "NO_ACTIVE_INTERVAL" if active_ms <= 0 else None
    )
    english_supported = transcript.language.lower() == "en" or transcript.language.lower().startswith("en-")
    disfluency_available = rate_available and aligned and english_supported
    disfluency_reason = (
        "LOW_AUDIO_QUALITY" if not acceptable else
        "SHORT_CLIP" if not long_enough else
        "WORD_ALIGNMENT_UNAVAILABLE" if not aligned else
        "INSUFFICIENT_WORDS" if not enough_words else
        "UNSUPPORTED_LANGUAGE" if not english_supported else None
    )
    def normalize_token(value: str) -> str:
        return value.lower().strip(".,!?;:\"'()[]{}")

    filler_count = sum(
        1 for word, _ in words if normalize_token(word.text) in ENGLISH_FILLERS
    )
    repetition_candidates = 0
    for intervals in by_speaker.values():
        ordered = sorted(
            [(word.start_ms, word.end_ms, normalize_token(word.text)) for word, segment in words
             if segment.speaker_id is not None and (word, segment) in words],
            key=lambda item: (item[0], item[1], item[2]),
        )
        for previous, current in zip(ordered, ordered[1:]):
            if previous[2] and previous[2] == current[2] and 0 <= current[0] - previous[1] <= 500:
                repetition_candidates += 1
        break
    repetition_available = disfluency_available and bool(by_speaker)
    repetition_reason = disfluency_reason or ("SPEAKER_UNAVAILABLE" if not by_speaker else None)

    pause_features = [
        feature(
            "pause_count", len(pauses), "count",
            f"Count same-speaker inter-word gaps >= {min_pause_ms} ms.",
            "same_speaker_gap_count",
            available=pause_available, reason=pause_reason,
        ),
        feature(
            "pause_duration_median", int(median(pauses)) if pauses else 0, "ms",
            "Median of same-speaker inter-word gaps meeting the minimum threshold.",
            "milliseconds_without_scaling",
            available=pause_available, reason=pause_reason,
        ),
        feature(
            "pause_duration_p95", _percentile_95(pauses), "ms",
            "Nearest-rank p95 of same-speaker inter-word gaps meeting the minimum threshold.",
            "nearest_rank_p95_milliseconds",
            available=pause_available, reason=pause_reason,
        ),
    ]
    features = [
        feature(
            "speaking_rate", round(speaking_rate, 3) if speaking_rate is not None else None,
            "words_per_minute", "Aligned transcript word count divided by full source duration.",
            "full_source_duration_minutes",
            available=rate_available, reason=rate_reason,
        ),
        feature(
            "articulation_rate", round(articulation_rate, 3) if articulation_rate is not None else None,
            "words_per_minute", "Aligned word count divided by the union of word-active intervals.",
            "union_of_word_active_intervals_minutes",
            available=articulation_available, reason=articulation_reason,
        ),
        *pause_features,
        feature(
            "filler_count", filler_count, "count",
            "Count English lexical fillers from the versioned en-filler-v1 inventory.",
            "lexical_token_count", available=disfluency_available, reason=disfluency_reason,
        ),
        feature(
            "filler_rate_per_minute", round(filler_count * 60_000 / duration_ms, 3), "fillers_per_minute",
            "English filler count divided by full source duration.",
            "full_source_duration_minutes", available=disfluency_available, reason=disfluency_reason,
        ),
        feature(
            "repetition_candidate_count", repetition_candidates, "count",
            "Count adjacent same-speaker repeated normalized tokens with a gap <= 500 ms; candidates are not intent or diagnosis.",
            "same_speaker_adjacent_token_pairs", available=repetition_available, reason=repetition_reason,
        ),
        feature(
            "pronunciation_evidence", None, "availability",
            "Requires validated phonetic alignment and a declared language-specific scoring contract.",
            "not_applicable",
            available=False, reason="LANGUAGE_CAPABILITY_NOT_DECLARED",
        ),
        feature(
            "disfluency_evidence", None, "availability",
            "Requires a declared language-specific disfluency inventory and validated alignment.",
            "not_applicable",
            available=False, reason="LANGUAGE_CAPABILITY_NOT_DECLARED",
        ),
        feature(
            "prosodic_evidence", None, "availability",
            "Requires declared language support and validated signal-quality/prosodic measurements.",
            "not_applicable",
            available=False, reason="PROSODIC_CAPABILITY_NOT_DECLARED",
        ),
    ]
    return {
        "schema_version": "1.0.0",
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "transcript_id": transcript.transcript_id,
        "transcript_revision": transcript_revision,
        "asset_id": transcript.asset_id,
        "language": transcript.language,
        "provider": provenance.provider,
        "model": provenance.model,
        "source_audio_sha256": provenance.audio_sha256,
        "generated_at": provenance.generated_at.isoformat(),
        "input_profile": {
            "duration_ms": duration_ms,
            "word_count": len(words),
            "audio_quality": audio_quality,
            "language_capability": "word-alignment-only",
        },
        "feature_configuration": configuration,
        "features": features,
    }

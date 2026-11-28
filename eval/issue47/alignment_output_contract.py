"""Strict, privacy-safe validation contract for WhisperX word alignment output.

This module is deliberately independent of the ASR and workflow implementation.
It validates an in-memory aligner response and returns private word rows for the
caller; callers must never serialize those rows into uploaded artifacts.
"""
from __future__ import annotations

import math
import unicodedata
from difflib import SequenceMatcher
from typing import Any

OVERLAP_TOLERANCE_SECONDS = 0.02


def _normalise_token(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split())


def validate_alignment_response(
    result: Any,
    transcript: str,
    duration: float,
    *,
    overlap_tolerance: float = OVERLAP_TOLERANCE_SECONDS,
) -> dict[str, Any]:
    """Validate response shape, transcript coverage and every word timestamp."""
    if isinstance(duration, bool) or not isinstance(duration, (int, float)):
        raise ValueError("audio duration must be numeric")
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("audio duration must be finite and positive")
    if (
        isinstance(overlap_tolerance, bool)
        or not isinstance(overlap_tolerance, (int, float))
        or not math.isfinite(overlap_tolerance)
        or overlap_tolerance < 0
    ):
        raise ValueError("overlap tolerance must be finite and non-negative")
    if not isinstance(transcript, str) or not transcript.split():
        raise ValueError("expected transcript must contain at least one word")
    if not isinstance(result, dict):
        raise ValueError("aligner response must be an object")
    segments = result.get("segments")
    if not isinstance(segments, list) or not segments:
        raise ValueError("aligner response segments must be a non-empty list")

    raw_words: list[Any] = []
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("aligner segment must be an object")
        segment_words = segment.get("words")
        if not isinstance(segment_words, list):
            raise ValueError("aligner segment words must be a list")
        raw_words.extend(segment_words)

    expected = [_normalise_token(token) for token in transcript.split()]
    returned_tokens: list[str] = []
    timestamp_valid: list[bool] = []
    valid_rows: list[dict[str, Any] | None] = []
    timestamp_failures = malformed_words = 0
    previous_start = previous_end = 0.0

    for raw in raw_words:
        if not isinstance(raw, dict):
            malformed_words += 1
            continue
        token_value = raw.get("word")
        if not isinstance(token_value, str) or not _normalise_token(token_value):
            malformed_words += 1
            continue
        token = _normalise_token(token_value)
        returned_tokens.append(token)

        start, end = raw.get("start"), raw.get("end")
        valid = (
            not isinstance(start, bool)
            and not isinstance(end, bool)
            and isinstance(start, (int, float))
            and isinstance(end, (int, float))
            and math.isfinite(start)
            and math.isfinite(end)
            and start >= 0
            and end > start
            and end <= duration
            and start >= previous_start
            and end >= previous_end
            and (not timestamp_valid or start >= previous_end - overlap_tolerance)
        )
        if not valid:
            timestamp_failures += 1
            timestamp_valid.append(False)
            valid_rows.append(None)
            continue
        timestamp_valid.append(True)
        valid_rows.append(
            {"word": token_value.strip(), "start": round(float(start), 4), "end": round(float(end), 4)}
        )
        previous_start, previous_end = float(start), float(end)

    matcher = SequenceMatcher(a=expected, b=returned_tokens, autojunk=False)
    matched_pairs: list[tuple[int, int]] = []
    for block in matcher.get_matching_blocks():
        matched_pairs.extend((block.a + offset, block.b + offset) for offset in range(block.size))

    aligned_words: list[dict[str, Any]] = []
    aligned_expected_indices: set[int] = set()
    for expected_index, returned_index in matched_pairs:
        row = valid_rows[returned_index]
        if row is not None:
            aligned_words.append(row)
            aligned_expected_indices.add(expected_index)

    missing_word_timestamps = len(expected) - len(aligned_expected_indices)
    sequence_matches = expected == returned_tokens
    complete = (
        sequence_matches
        and not malformed_words
        and not timestamp_failures
        and missing_word_timestamps == 0
        and len(aligned_words) == len(expected)
    )
    return {
        "complete": complete,
        "expected_word_count": len(expected),
        "returned_word_count": len(returned_tokens),
        "aligned_word_count": len(aligned_words),
        "missing_word_timestamp_count": missing_word_timestamps,
        "timestamp_validation_failure_count": timestamp_failures,
        "malformed_word_count": malformed_words,
        "word_sequence_matches": sequence_matches,
        "words": aligned_words,
    }

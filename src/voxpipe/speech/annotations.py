"""Deterministic, revision-bound conversation timing annotations.

These measurements describe temporal relationships only. They do not infer
speaker intent, emotion, personality, or conversational meaning.
"""
from __future__ import annotations

from typing import Any

from voxpipe.speech.conversation import validate_conversation_timeline


ALGORITHM = "voxpipe.conversation-timing"
ALGORITHM_VERSION = "1.0.0"


def derive_timing_annotations(
    timeline: dict[str, Any],
    *,
    min_pause_ms: int = 300,
    max_response_latency_ms: int = 10_000,
) -> list[dict[str, Any]]:
    """Derive pauses, observable overlaps and conservative response latency.

    A response latency is available only for adjacent, assigned, different
    speakers whose turns do not overlap and whose gap is within the configured
    bound. Ambiguous pairs are returned as unavailable rather than guessed.
    """
    if isinstance(min_pause_ms, bool) or not isinstance(min_pause_ms, int) or min_pause_ms < 1:
        raise ValueError("min_pause_ms must be a positive integer")
    if (
        isinstance(max_response_latency_ms, bool)
        or not isinstance(max_response_latency_ms, int)
        or max_response_latency_ms < 1
    ):
        raise ValueError("max_response_latency_ms must be a positive integer")

    validate_conversation_timeline(timeline)
    turns = timeline["turns"]
    common = {
        "schema_version": "1.0.0",
        "algorithm": ALGORITHM,
        "algorithm_version": ALGORITHM_VERSION,
        "transcript_id": timeline["transcript_id"],
        "transcript_revision": timeline["transcript_revision"],
        "unit": "ms",
    }
    annotations: list[dict[str, Any]] = []

    def add(kind: str, start: int, end: int, sources: list[dict[str, Any]], **extra: Any) -> None:
        source_turn_ids = [turn["turn_id"] for turn in sources]
        source_segment_ids = sorted({
            segment_id
            for turn in sources
            for segment_id in turn["source_segment_ids"]
        })
        identity = ":".join([
            timeline["transcript_id"],
            str(timeline["transcript_revision"]),
            kind,
            str(start),
            str(end),
            ":".join(source_turn_ids),
        ])
        annotations.append({
            **common,
            "annotation_id": identity,
            "annotation_type": kind,
            "start_ms": start,
            "end_ms": end,
            "duration_ms": end - start,
            "confidence": None,
            "confidence_state": "not_calibrated",
            "source_turn_ids": source_turn_ids,
            "source_segment_ids": source_segment_ids,
            **extra,
        })

    by_speaker: dict[str, list[dict[str, Any]]] = {}
    for turn in turns:
        if turn["speaker_state"] == "assigned":
            by_speaker.setdefault(turn["speaker_id"], []).append(turn)
    for speaker_id, stream in sorted(by_speaker.items()):
        stream.sort(key=lambda turn: (turn["start_ms"], turn["end_ms"], turn["turn_id"]))
        for previous, current in zip(stream, stream[1:]):
            gap = current["start_ms"] - previous["end_ms"]
            if gap >= min_pause_ms:
                add(
                    "pause", previous["end_ms"], current["start_ms"], [previous, current],
                    speaker_id=speaker_id, availability="available",
                    derivation="same-speaker gap between consecutive turns >= 300 ms",
                )

    # Global silence is distinct from a same-speaker pause. V1 uses transcript
    # gaps as a proxy because frame-level VAD intervals are not persisted.
    for previous, current in zip(turns, turns[1:]):
        gap_start = previous["end_ms"]
        gap_end = current["start_ms"]
        if gap_end - gap_start >= 300:
            add(
                "silence", gap_start, gap_end, [previous, current],
                availability="available",
                interpretation="transcript_gap_proxy",
                derivation="gap between consecutive transcript turns >= 300 ms; not frame-level VAD",
            )

    # Overlap is observable; timing alone cannot establish intent to interrupt.
    for index, left in enumerate(turns):
        for right in turns[index + 1:]:
            if right["start_ms"] >= left["end_ms"]:
                break
            if (
                left["speaker_state"] == "assigned"
                and right["speaker_state"] == "assigned"
                and left["speaker_id"] != right["speaker_id"]
            ):
                add(
                    "overlap",
                    max(left["start_ms"], right["start_ms"]),
                    min(left["end_ms"], right["end_ms"]),
                    [left, right],
                    speaker_ids=[left["speaker_id"], right["speaker_id"]],
                    availability="available",
                    interpretation="temporal_overlap_only",
                    overlap_kind=(
                        "simultaneous_speech"
                        if left["start_ms"] == right["start_ms"]
                        else "overlapping_entry"
                    ),
                    derivation="intersection of overlapping turns from different assigned speakers",
                )

    for previous, current in zip(turns, turns[1:]):
        if previous["speaker_state"] != "assigned" or current["speaker_state"] != "assigned":
            add(
                "response_latency", previous["end_ms"],
                max(previous["end_ms"], current["start_ms"]), [previous, current],
                availability="unavailable", reason_code="SPEAKER_UNAVAILABLE",
                derivation="requires adjacent turns with two assigned, different speakers",
            )
            continue
        if previous["speaker_id"] == current["speaker_id"]:
            continue
        if current["start_ms"] < previous["end_ms"]:
            add(
                "response_latency", current["start_ms"], previous["end_ms"], [previous, current],
                availability="unavailable", reason_code="OVERLAPPING_TURNS",
                derivation="response latency is undefined for overlapping adjacent turns",
            )
            continue
        latency = current["start_ms"] - previous["end_ms"]
        if timeline["duration_ms"] < 1_000:
            add(
                "response_latency",
                previous["end_ms"],
                current["start_ms"],
                [previous, current],
                availability="unavailable",
                reason_code="SHORT_CLIP",
                derivation="response latency requires a source clip of at least 1,000 ms",
            )
            continue
        if latency > max_response_latency_ms:
            add(
                "response_latency", previous["end_ms"], current["start_ms"], [previous, current],
                availability="unavailable", reason_code="GAP_EXCEEDS_BOUND",
                derivation="response latency is bounded to 10,000 ms",
            )
            continue
        add(
            "response_latency", previous["end_ms"], current["start_ms"], [previous, current],
            availability="available",
            speaker_ids=[previous["speaker_id"], current["speaker_id"]],
            derivation="gap from previous turn end to immediately following different-speaker turn start",
        )

    annotations.sort(key=lambda item: (
        item["start_ms"], item["end_ms"], item["annotation_type"], item["annotation_id"]
    ))
    return annotations

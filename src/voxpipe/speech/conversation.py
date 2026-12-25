"""Revision-bound, overlap-aware conversation timeline validation."""

from __future__ import annotations

from datetime import datetime
import math
import re
from typing import Any
from uuid import UUID

_SHA256 = re.compile(r"^[a-f0-9]{64}$")


class ConversationTimelineValidationError(ValueError):
    """A timeline violates the public conversation contract."""


def _require_uuid(value: Any, field: str) -> None:
    try:
        UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise ConversationTimelineValidationError(f"{field} must be a UUID") from None


def _require_positive_int(value: Any, field: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ConversationTimelineValidationError(f"{field} must be a positive integer")


def validate_conversation_timeline(
    timeline: dict[str, Any],
    *,
    expected_asset_id: str | None = None,
    expected_transcript_id: str | None = None,
    expected_transcript_revision: int | None = None,
    valid_speaker_ids: set[str] | None = None,
    valid_segment_ids: set[str] | None = None,
) -> None:
    """Validate identity, source links, bounds and overlap semantics.

    Turns are globally ordered by start time. A known speaker's stream is
    non-overlapping and monotonic; simultaneous speech is represented by
    overlapping turns from different speakers sharing an overlap group.
    Unknown/unassigned turns remain explicit and are never guessed.
    """
    if not isinstance(timeline, dict):
        raise ConversationTimelineValidationError("timeline must be an object")
    if timeline.get("schema_version") != "1.0.0":
        raise ConversationTimelineValidationError("unsupported schema_version")

    for field in ("conversation_id", "asset_id", "transcript_id"):
        _require_uuid(timeline.get(field), field)
    if expected_asset_id is not None:
        _require_uuid(expected_asset_id, "expected_asset_id")
        if UUID(timeline["asset_id"]) != UUID(expected_asset_id):
            raise ConversationTimelineValidationError("timeline asset_id does not match the requested asset")
    if expected_transcript_id is not None:
        _require_uuid(expected_transcript_id, "expected_transcript_id")
        if UUID(timeline["transcript_id"]) != UUID(expected_transcript_id):
            raise ConversationTimelineValidationError("timeline transcript_id does not match the requested transcript")

    _require_positive_int(timeline.get("transcript_revision"), "transcript_revision")
    _require_positive_int(timeline.get("duration_ms"), "duration_ms")
    revision = timeline["transcript_revision"]
    if expected_transcript_revision is not None:
        _require_positive_int(expected_transcript_revision, "expected_transcript_revision")
        if revision != expected_transcript_revision:
            raise ConversationTimelineValidationError("timeline transcript revision is stale")
    duration_ms = timeline["duration_ms"]

    created_at = timeline.get("created_at")
    if not isinstance(created_at, str):
        raise ConversationTimelineValidationError("created_at must be a timezone-aware timestamp")
    try:
        parsed_created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        raise ConversationTimelineValidationError("created_at must be a timezone-aware timestamp") from None
    if parsed_created_at.tzinfo is None or parsed_created_at.utcoffset() is None:
        raise ConversationTimelineValidationError("created_at must be a timezone-aware timestamp")

    provenance = timeline.get("provenance")
    if not isinstance(provenance, dict):
        raise ConversationTimelineValidationError("provenance is required")
    for field in ("algorithm", "algorithm_version"):
        value = provenance.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise ConversationTimelineValidationError(f"provenance {field} is required and bounded")
    digest = provenance.get("source_audio_sha256")
    if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ConversationTimelineValidationError("source_audio_sha256 must be lowercase SHA-256")
    if provenance.get("source_transcript_revision") != revision:
        raise ConversationTimelineValidationError("provenance transcript revision does not match timeline")

    turns = timeline.get("turns")
    if not isinstance(turns, list):
        raise ConversationTimelineValidationError("turns must be an array")

    turn_ids: set[str] = set()
    normalized: list[dict[str, Any]] = []
    previous_global_start = -1
    last_end_by_speaker: dict[str, int] = {}
    for turn in turns:
        if not isinstance(turn, dict):
            raise ConversationTimelineValidationError("each turn must be an object")
        _require_uuid(turn.get("turn_id"), "turn_id")
        if turn["turn_id"] in turn_ids:
            raise ConversationTimelineValidationError("turn_id values must be unique")
        turn_ids.add(turn["turn_id"])

        start_ms, end_ms = turn.get("start_ms"), turn.get("end_ms")
        if (not isinstance(start_ms, int) or isinstance(start_ms, bool)
                or not isinstance(end_ms, int) or isinstance(end_ms, bool)
                or start_ms < 0 or end_ms <= start_ms or end_ms > duration_ms):
            raise ConversationTimelineValidationError("turn interval must be a valid half-open range within duration")
        if start_ms < previous_global_start:
            raise ConversationTimelineValidationError("turns must be globally ordered by start_ms")
        previous_global_start = start_ms

        speaker_state = turn.get("speaker_state")
        speaker_id = turn.get("speaker_id")
        if speaker_state not in {"assigned", "unknown", "unassigned"}:
            raise ConversationTimelineValidationError("speaker_state must be assigned, unknown, or unassigned")
        if speaker_state == "assigned":
            _require_uuid(speaker_id, "speaker_id")
            if valid_speaker_ids is not None and speaker_id not in valid_speaker_ids:
                raise ConversationTimelineValidationError("turn references a speaker outside the source transcript")
            if speaker_id in last_end_by_speaker and start_ms < last_end_by_speaker[speaker_id]:
                raise ConversationTimelineValidationError("a speaker stream cannot contain overlapping or reversed turns")
            last_end_by_speaker[speaker_id] = end_ms
        elif speaker_id is not None:
            raise ConversationTimelineValidationError("unknown or unassigned turns must not claim a speaker_id")

        confidence = turn.get("confidence")
        if confidence is not None and (
            not isinstance(confidence, (int, float)) or isinstance(confidence, bool)
            or not math.isfinite(confidence) or not 0 <= confidence <= 1
        ):
            raise ConversationTimelineValidationError("confidence must be finite and between 0 and 1")

        segment_ids = turn.get("source_segment_ids")
        if not isinstance(segment_ids, list) or not segment_ids:
            raise ConversationTimelineValidationError("each turn must link at least one source segment")
        if len(set(segment_ids)) != len(segment_ids):
            raise ConversationTimelineValidationError("source_segment_ids must be unique within a turn")
        for segment_id in segment_ids:
            _require_uuid(segment_id, "source_segment_id")
            if valid_segment_ids is not None and segment_id not in valid_segment_ids:
                raise ConversationTimelineValidationError("turn references a segment outside the source transcript")

        overlap_group_id = turn.get("overlap_group_id")
        if overlap_group_id is not None:
            _require_uuid(overlap_group_id, "overlap_group_id")
        normalized.append({
            "start_ms": start_ms,
            "end_ms": end_ms,
            "speaker_id": speaker_id,
            "overlap_group_id": overlap_group_id,
        })

    for index, left in enumerate(normalized):
        for right in normalized[index + 1:]:
            if right["start_ms"] >= left["end_ms"]:
                break
            if left["speaker_id"] is not None and right["speaker_id"] is not None and left["speaker_id"] != right["speaker_id"]:
                if left["overlap_group_id"] is None or left["overlap_group_id"] != right["overlap_group_id"]:
                    raise ConversationTimelineValidationError("overlapping speakers must share an explicit overlap_group_id")

    overlap_groups: dict[str, list[dict[str, Any]]] = {}
    for turn in normalized:
        group_id = turn["overlap_group_id"]
        if group_id is not None:
            overlap_groups.setdefault(group_id, []).append(turn)
    for group in overlap_groups.values():
        if len(group) < 2:
            raise ConversationTimelineValidationError("an overlap group must contain at least two turns")
        for turn in group:
            if not any(
                other is not turn
                and turn["start_ms"] < other["end_ms"]
                and other["start_ms"] < turn["end_ms"]
                for other in group
            ):
                raise ConversationTimelineValidationError("every overlap-group turn must overlap another group member")

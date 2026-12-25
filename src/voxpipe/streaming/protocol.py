"""Versioned streaming session/chunk protocol and deterministic state machine."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import re
from uuid import UUID

_SHA256 = re.compile(r"^[a-f0-9]{64}$")
MAX_CHUNK_BYTES = 1_048_576
MAX_CHUNK_DURATION_MS = 1_000
MAX_SESSION_DURATION_MS = 3_600_000


class StreamingProtocolError(ValueError):
    """A streaming envelope or state transition violates the protocol."""


class SessionState(StrEnum):
    CREATED = "created"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class StreamingLimits:
    max_chunk_bytes: int = MAX_CHUNK_BYTES
    max_chunk_duration_ms: int = MAX_CHUNK_DURATION_MS
    max_session_duration_ms: int = MAX_SESSION_DURATION_MS

    def __post_init__(self):
        if not 1 <= self.max_chunk_bytes <= MAX_CHUNK_BYTES:
            raise StreamingProtocolError("max_chunk_bytes exceeds the protocol bound")
        if not 1 <= self.max_chunk_duration_ms <= MAX_CHUNK_DURATION_MS:
            raise StreamingProtocolError("max_chunk_duration_ms exceeds the protocol bound")
        if not 1 <= self.max_session_duration_ms <= MAX_SESSION_DURATION_MS:
            raise StreamingProtocolError("max_session_duration_ms exceeds the protocol bound")


@dataclass(frozen=True, slots=True)
class ChunkEnvelope:
    session_id: str
    chunk_id: str
    sequence: int
    start_ms: int
    duration_ms: int
    byte_length: int
    payload_sha256: str
    content_type: str = "audio/pcm"

    def __post_init__(self):
        for name in ("session_id", "chunk_id"):
            try:
                UUID(getattr(self, name))
            except (ValueError, TypeError, AttributeError):
                raise StreamingProtocolError(f"{name} must be a UUID") from None
        for name, value in (("sequence", self.sequence), ("start_ms", self.start_ms),
                            ("duration_ms", self.duration_ms), ("byte_length", self.byte_length)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise StreamingProtocolError(f"{name} must be a non-negative integer")
        if self.duration_ms < 1 or self.duration_ms > MAX_CHUNK_DURATION_MS:
            raise StreamingProtocolError("chunk duration is outside the protocol bound")
        if self.byte_length < 1 or self.byte_length > MAX_CHUNK_BYTES:
            raise StreamingProtocolError("chunk byte length is outside the protocol bound")
        if not isinstance(self.payload_sha256, str) or not _SHA256.fullmatch(self.payload_sha256):
            raise StreamingProtocolError("payload_sha256 must be a lowercase SHA-256 digest")
        if self.content_type not in {"audio/pcm", "audio/wav"}:
            raise StreamingProtocolError("content_type is not supported by protocol v1")


@dataclass(frozen=True, slots=True)
class StreamEvent:
    event_id: str
    session_id: str
    event_sequence: int
    event_type: str
    protocol_version: str
    payload: dict


@dataclass
class StreamingSession:
    session_id: str
    created_at_ms: int
    expires_at_ms: int
    limits: StreamingLimits = field(default_factory=StreamingLimits)
    state: SessionState = SessionState.CREATED
    next_sequence: int = 0
    last_chunk_end_ms: int = 0
    accepted_chunks: dict[int, str] = field(default_factory=dict)
    event_sequence: int = 0
    final_revision: int = 0

    def __post_init__(self):
        try:
            UUID(self.session_id)
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError("session_id must be a UUID") from None
        if self.created_at_ms < 0 or self.expires_at_ms <= self.created_at_ms:
            raise StreamingProtocolError("session expiry must follow creation")
        if self.expires_at_ms - self.created_at_ms > self.limits.max_session_duration_ms:
            raise StreamingProtocolError("session duration exceeds the protocol bound")

    def _ensure_live(self, now_ms: int) -> None:
        if now_ms >= self.expires_at_ms and self.state not in {
            SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.FAILED
        }:
            self.state = SessionState.EXPIRED
        if self.state == SessionState.EXPIRED:
            raise StreamingProtocolError("session has expired")
        if self.state in {SessionState.COMPLETED, SessionState.CANCELLED, SessionState.FAILED}:
            raise StreamingProtocolError(f"session is terminal: {self.state.value}")

    def accept_chunk(self, chunk: ChunkEnvelope, *, now_ms: int) -> str:
        self._ensure_live(now_ms)
        if chunk.session_id != self.session_id:
            raise StreamingProtocolError("chunk belongs to a different session")
        if chunk.byte_length > self.limits.max_chunk_bytes or chunk.duration_ms > self.limits.max_chunk_duration_ms:
            raise StreamingProtocolError("chunk exceeds negotiated session limits")
        existing = self.accepted_chunks.get(chunk.sequence)
        if existing is not None:
            if existing == chunk.payload_sha256:
                return "duplicate"
            raise StreamingProtocolError("sequence was already used by a different chunk payload")
        if chunk.sequence != self.next_sequence:
            raise StreamingProtocolError("chunk sequence is out of order")
        if chunk.start_ms < self.last_chunk_end_ms:
            raise StreamingProtocolError("chunk timestamps overlap or move backwards")
        self.accepted_chunks[chunk.sequence] = chunk.payload_sha256
        self.next_sequence += 1
        self.last_chunk_end_ms = chunk.start_ms + chunk.duration_ms
        self.state = SessionState.ACTIVE
        return "accepted"

    def partial_hypothesis(self, *, text: str, source_sequence: int, now_ms: int) -> StreamEvent:
        self._ensure_live(now_ms)
        if not isinstance(text, str) or len(text) > 16_384:
            raise StreamingProtocolError("partial hypothesis text is invalid or too large")
        if source_sequence < 0 or source_sequence >= self.next_sequence:
            raise StreamingProtocolError("partial hypothesis must reference an accepted chunk")
        return self._event("transcript.partial", {
            "text": text, "source_chunk_sequence": source_sequence, "immutable": False,
        })

    def final_segment(self, *, segment_id: str, text: str, start_ms: int, end_ms: int,
                      source_sequence: int, now_ms: int) -> StreamEvent:
        self._ensure_live(now_ms)
        try:
            UUID(segment_id)
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError("segment_id must be a UUID") from None
        if source_sequence < 0 or source_sequence >= self.next_sequence:
            raise StreamingProtocolError("final segment must reference an accepted chunk")
        if not isinstance(text, str) or not text.strip() or len(text) > 16_384:
            raise StreamingProtocolError("final segment text is invalid or too large")
        if start_ms < 0 or end_ms <= start_ms or end_ms > self.last_chunk_end_ms:
            raise StreamingProtocolError("final segment interval is outside accepted audio")
        self.final_revision += 1
        return self._event("transcript.final", {
            "segment_id": segment_id, "text": text, "start_ms": start_ms, "end_ms": end_ms,
            "source_chunk_sequence": source_sequence, "transcript_revision": self.final_revision,
            "immutable": True,
        })

    def cancel(self, *, now_ms: int) -> None:
        self._ensure_live(now_ms)
        self.state = SessionState.CANCELLED

    def complete(self, *, now_ms: int) -> None:
        self._ensure_live(now_ms)
        self.state = SessionState.COMPLETED

    def _event(self, event_type: str, payload: dict) -> StreamEvent:
        self.event_sequence += 1
        return StreamEvent(
            event_id=f"{self.session_id}:{self.event_sequence}",
            session_id=self.session_id,
            event_sequence=self.event_sequence,
            event_type=event_type,
            protocol_version="1.0.0",
            payload=payload,
        )

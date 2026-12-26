"""Versioned streaming session/chunk protocol and deterministic state machine."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from threading import RLock
from types import MappingProxyType
from typing import Mapping, Protocol
from uuid import UUID, uuid4

_SHA256 = re.compile(r"^[a-f0-9]{64}$")
_ERROR_CODE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
MAX_CHUNK_BYTES = 1_048_576
MAX_CHUNK_DURATION_MS = 1_000
MAX_SESSION_DURATION_MS = 3_600_000
MAX_CONCURRENT_SESSIONS = 100
MAX_CHUNKS_PER_SESSION = 36_000
MAX_EVENTS_PER_SESSION = 100_000
PROTOCOL_VERSION = "1.0.0"
SUPPORTED_PROTOCOL_VERSIONS = (PROTOCOL_VERSION,)


class StreamingProtocolError(ValueError):
    """A streaming envelope or state transition violates the protocol."""


class StreamingSessionNotFound(StreamingProtocolError):
    """The authenticated tenant does not own the requested session."""


class StreamingSessionLimitExceeded(StreamingProtocolError):
    """The tenant has reached its negotiated concurrent-session limit."""


class StreamingResourceReleaseError(StreamingProtocolError):
    """One or more session-owned resources could not be released."""

    def __init__(self, failed_count: int) -> None:
        self.failed_count = failed_count
        super().__init__(f"{failed_count} streaming session resource(s) could not be released")


class CloseableStreamingResource(Protocol):
    """A provider stream, file handle, or temporary resource owned by a session."""

    def close(self) -> None:
        """Release the underlying provider/storage resource."""
        ...


def negotiate_protocol_version(offered_versions: tuple[str, ...] | list[str]) -> str:
    """Select the newest protocol version shared by client and server."""
    if isinstance(offered_versions, (str, bytes)) or not isinstance(offered_versions, (tuple, list)):
        raise StreamingProtocolError("offered protocol versions must be a non-empty list")
    if not offered_versions or any(not isinstance(version, str) for version in offered_versions):
        raise StreamingProtocolError("offered protocol versions must be a non-empty list of strings")
    for supported in reversed(SUPPORTED_PROTOCOL_VERSIONS):
        if supported in offered_versions:
            return supported
    raise StreamingProtocolError("no mutually supported streaming protocol version")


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
    max_concurrent_sessions: int = 4
    max_chunks_per_session: int = 36_000
    max_events_per_session: int = 10_000

    def __post_init__(self):
        bounds = (
            ("max_chunk_bytes", self.max_chunk_bytes, MAX_CHUNK_BYTES),
            ("max_chunk_duration_ms", self.max_chunk_duration_ms, MAX_CHUNK_DURATION_MS),
            ("max_session_duration_ms", self.max_session_duration_ms, MAX_SESSION_DURATION_MS),
            ("max_concurrent_sessions", self.max_concurrent_sessions, MAX_CONCURRENT_SESSIONS),
            ("max_chunks_per_session", self.max_chunks_per_session, MAX_CHUNKS_PER_SESSION),
            ("max_events_per_session", self.max_events_per_session, MAX_EVENTS_PER_SESSION),
        )
        for name, value, maximum in bounds:
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
                raise StreamingProtocolError(f"{name} must be between 1 and {maximum}")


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
                canonical = str(UUID(getattr(self, name)))
            except (ValueError, TypeError, AttributeError):
                raise StreamingProtocolError(f"{name} must be a UUID") from None
            object.__setattr__(self, name, canonical)
        for name, value in (("sequence", self.sequence), ("start_ms", self.start_ms),
                            ("duration_ms", self.duration_ms), ("byte_length", self.byte_length)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise StreamingProtocolError(f"{name} must be a non-negative integer")
        if not 1 <= self.duration_ms <= MAX_CHUNK_DURATION_MS:
            raise StreamingProtocolError("chunk duration is outside the protocol bound")
        if not 1 <= self.byte_length <= MAX_CHUNK_BYTES:
            raise StreamingProtocolError("chunk byte length is outside the protocol bound")
        if not isinstance(self.payload_sha256, str) or not _SHA256.fullmatch(self.payload_sha256):
            raise StreamingProtocolError("payload_sha256 must be a lowercase SHA-256 digest")
        if not isinstance(self.content_type, str) or self.content_type not in {"audio/pcm", "audio/wav"}:
            raise StreamingProtocolError("content_type is not supported by protocol v1")

    @property
    def protocol_version(self) -> str:
        return PROTOCOL_VERSION

    def to_dict(self) -> dict:
        return {
            "protocol_version": self.protocol_version,
            "session_id": self.session_id,
            "chunk_id": self.chunk_id,
            "sequence": self.sequence,
            "start_ms": self.start_ms,
            "duration_ms": self.duration_ms,
            "byte_length": self.byte_length,
            "payload_sha256": self.payload_sha256,
            "content_type": self.content_type,
        }


@dataclass(frozen=True, slots=True)
class StreamEvent:
    event_id: str
    session_id: str
    event_sequence: int
    event_type: str
    protocol_version: str
    payload: Mapping[str, object]

    def to_dict(self) -> dict:
        return {
            "protocol_version": self.protocol_version,
            "session_id": self.session_id,
            "event_id": self.event_id,
            "event_sequence": self.event_sequence,
            "event_type": self.event_type,
            "payload": dict(self.payload),
        }


@dataclass(frozen=True, slots=True)
class ResumeCursor:
    """The exact chunk/event positions a reconnecting client must resume from."""

    next_chunk_sequence: int
    last_event_sequence: int
    transcript_revision: int


@dataclass
class StreamingSession:
    session_id: str
    created_at_ms: int
    expires_at_ms: int
    limits: StreamingLimits = field(default_factory=StreamingLimits)
    state: SessionState = SessionState.CREATED
    next_sequence: int = 0
    last_chunk_end_ms: int = 0
    accepted_chunks: dict[int, ChunkEnvelope] = field(default_factory=dict)
    event_sequence: int = 0
    final_revision: int = 0
    final_segment_ids: set[str] = field(default_factory=set)
    _resources: list[CloseableStreamingResource] = field(default_factory=list, repr=False)
    _events: list[StreamEvent] = field(default_factory=list, repr=False)
    _releasing: bool = field(default=False, repr=False)
    _lock: RLock = field(default_factory=RLock, repr=False, compare=False)

    def __post_init__(self):
        try:
            self.session_id = str(UUID(self.session_id))
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError("session_id must be a UUID") from None
        if not isinstance(self.limits, StreamingLimits):
            raise StreamingProtocolError("limits must be a StreamingLimits instance")
        if not isinstance(self.state, SessionState):
            raise StreamingProtocolError("state must be a SessionState")
        for name, value in (("created_at_ms", self.created_at_ms), ("expires_at_ms", self.expires_at_ms)):
            if isinstance(value, bool) or not isinstance(value, int):
                raise StreamingProtocolError(f"{name} must be an integer")
        if self.created_at_ms < 0 or self.expires_at_ms <= self.created_at_ms:
            raise StreamingProtocolError("session expiry must follow creation")
        if self.expires_at_ms - self.created_at_ms > self.limits.max_session_duration_ms:
            raise StreamingProtocolError("session duration exceeds the protocol bound")

    @property
    def protocol_version(self) -> str:
        return PROTOCOL_VERSION

    @property
    def resume_cursor(self) -> ResumeCursor:
        with self._lock:
            return ResumeCursor(
                next_chunk_sequence=self.next_sequence,
                last_event_sequence=self.event_sequence,
                transcript_revision=self.final_revision,
            )

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "protocol_version": PROTOCOL_VERSION,
                "session_id": self.session_id,
                "state": self.state.value,
                "created_at_ms": self.created_at_ms,
                "expires_at_ms": self.expires_at_ms,
                "limits": {
                    "max_chunk_bytes": self.limits.max_chunk_bytes,
                    "max_chunk_duration_ms": self.limits.max_chunk_duration_ms,
                    "max_session_duration_ms": self.limits.max_session_duration_ms,
                    "max_concurrent_sessions": self.limits.max_concurrent_sessions,
                    "max_chunks_per_session": self.limits.max_chunks_per_session,
                    "max_events_per_session": self.limits.max_events_per_session,
                },
            }

    def _ensure_live(self, now_ms: int) -> None:
        self._validate_now(now_ms)
        if now_ms >= self.expires_at_ms and self.state not in {
            SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.FAILED
        }:
            self._terminate(SessionState.EXPIRED, "session.expired", {})
        if self.state == SessionState.EXPIRED:
            raise StreamingProtocolError("session has expired")
        if self.state in {SessionState.COMPLETED, SessionState.CANCELLED, SessionState.FAILED}:
            raise StreamingProtocolError(f"session is terminal: {self.state.value}")

    @staticmethod
    def _validate_now(now_ms: int) -> None:
        if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms < 0:
            raise StreamingProtocolError("now_ms must be a non-negative integer")

    def register_resource(self, resource: CloseableStreamingResource, *, now_ms: int) -> None:
        """Transfer ownership of a closeable provider/storage handle to this session."""
        with self._lock:
            self._ensure_live(now_ms)
            if not callable(getattr(resource, "close", None)):
                raise StreamingProtocolError("session resources must expose close()")
            if self._releasing:
                raise StreamingProtocolError("resources cannot be registered during terminal cleanup")
            if any(existing is resource for existing in self._resources):
                raise StreamingProtocolError("the same resource cannot be registered twice")
            self._resources.append(resource)

    def release_resources(self) -> None:
        """Attempt every close; failed handles remain registered for an explicit retry."""
        with self._lock:
            if self._releasing:
                return
            self._releasing = True
            try:
                remaining: list[CloseableStreamingResource] = []
                for resource in reversed(self._resources):
                    try:
                        resource.close()
                    except Exception:
                        remaining.append(resource)
                self._resources = list(reversed(remaining))
            finally:
                self._releasing = False
            if remaining:
                raise StreamingResourceReleaseError(len(remaining))

    def classify_chunk(self, chunk: ChunkEnvelope, *, now_ms: int) -> str:
        """Validate an ingress envelope without advancing the durable chunk cursor."""
        with self._lock:
            self._ensure_live(now_ms)
            if not isinstance(chunk, ChunkEnvelope):
                raise StreamingProtocolError("chunk must be a ChunkEnvelope")
            if chunk.session_id != self.session_id:
                raise StreamingProtocolError("chunk belongs to a different session")
            if chunk.byte_length > self.limits.max_chunk_bytes or chunk.duration_ms > self.limits.max_chunk_duration_ms:
                raise StreamingProtocolError("chunk exceeds negotiated session limits")
            existing = self.accepted_chunks.get(chunk.sequence)
            if existing is not None:
                if existing == chunk:
                    return "duplicate"
                raise StreamingProtocolError("sequence was already used by a different chunk envelope")
            if any(existing_chunk.chunk_id == chunk.chunk_id for existing_chunk in self.accepted_chunks.values()):
                raise StreamingProtocolError("chunk_id was already used by another sequence")
            if chunk.sequence != self.next_sequence:
                raise StreamingProtocolError("chunk sequence is out of order")
            if len(self.accepted_chunks) >= self.limits.max_chunks_per_session:
                raise StreamingProtocolError("session chunk count limit reached")
            if chunk.start_ms < self.last_chunk_end_ms:
                raise StreamingProtocolError("chunk timestamps overlap or move backwards")
            return "new"

    def accept_chunk(self, chunk: ChunkEnvelope, *, now_ms: int) -> str:
        with self._lock:
            classification = self.classify_chunk(chunk, now_ms=now_ms)
            if classification == "duplicate":
                return classification
            self.accepted_chunks[chunk.sequence] = chunk
            self.next_sequence += 1
            self.last_chunk_end_ms = chunk.start_ms + chunk.duration_ms
            self.state = SessionState.ACTIVE
            return "accepted"

    def partial_hypothesis(self, *, text: str, source_sequence: int, now_ms: int) -> StreamEvent:
        with self._lock:
            self._ensure_live(now_ms)
            if not isinstance(text, str) or len(text) > 16_384:
                raise StreamingProtocolError("partial hypothesis text is invalid or too large")
            self._validate_source_sequence(source_sequence)
            self._ensure_transcript_event_capacity()
            return self._event("transcript.partial", {
                "text": text, "source_chunk_sequence": source_sequence, "immutable": False,
            })

    def final_segment(self, *, segment_id: str, text: str, start_ms: int, end_ms: int,
                      source_sequence: int, now_ms: int) -> StreamEvent:
        with self._lock:
            self._ensure_live(now_ms)
            try:
                segment_id = str(UUID(segment_id))
            except (ValueError, TypeError, AttributeError):
                raise StreamingProtocolError("segment_id must be a UUID") from None
            self._validate_source_sequence(source_sequence)
            source_chunk = self.accepted_chunks[source_sequence]
            if not isinstance(text, str) or not text.strip() or len(text) > 16_384:
                raise StreamingProtocolError("final segment text is invalid or too large")
            for name, value in (("start_ms", start_ms), ("end_ms", end_ms)):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise StreamingProtocolError(f"{name} must be an integer")
            chunk_end_ms = source_chunk.start_ms + source_chunk.duration_ms
            if start_ms < source_chunk.start_ms or end_ms <= start_ms or end_ms > chunk_end_ms:
                raise StreamingProtocolError("final segment interval is outside its source chunk")
            if segment_id in self.final_segment_ids:
                raise StreamingProtocolError("final segment ID was already used; corrections require a new segment ID")
            self._ensure_transcript_event_capacity()
            self.final_segment_ids.add(segment_id)
            self.final_revision += 1
            return self._event("transcript.final", {
                "segment_id": segment_id, "text": text, "start_ms": start_ms, "end_ms": end_ms,
                "source_chunk_sequence": source_sequence, "transcript_revision": self.final_revision,
                "immutable": True,
            })

    def _ensure_transcript_event_capacity(self) -> None:
        # Keep one event slot available for a terminal lifecycle event.
        if self.event_sequence >= self.limits.max_events_per_session - 1:
            raise StreamingProtocolError("session transcript event limit reached")

    def _validate_source_sequence(self, source_sequence: int) -> None:
        if (isinstance(source_sequence, bool) or not isinstance(source_sequence, int)
                or source_sequence < 0 or source_sequence not in self.accepted_chunks):
            raise StreamingProtocolError("transcript event must reference an accepted source chunk")

    def cancel(self, *, now_ms: int) -> StreamEvent:
        with self._lock:
            self._ensure_live(now_ms)
            return self._terminate(SessionState.CANCELLED, "session.cancelled", {})

    def complete(self, *, now_ms: int) -> StreamEvent:
        with self._lock:
            self._ensure_live(now_ms)
            return self._terminate(SessionState.COMPLETED, "session.completed", {
                "transcript_revision": self.final_revision,
            })

    def fail(self, *, error_code: str, now_ms: int) -> StreamEvent:
        with self._lock:
            self._ensure_live(now_ms)
            if not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code):
                raise StreamingProtocolError("error_code must be a stable uppercase code")
            return self._terminate(SessionState.FAILED, "session.failed", {"error_code": error_code})

    def expire(self, *, now_ms: int) -> StreamEvent:
        with self._lock:
            self._validate_now(now_ms)
            if self.state == SessionState.EXPIRED:
                self.release_resources()
                return self._events[-1] if self._events else self._event("session.expired", {})
            if self.state in {SessionState.COMPLETED, SessionState.CANCELLED, SessionState.FAILED}:
                raise StreamingProtocolError(f"session is terminal: {self.state.value}")
            if now_ms < self.expires_at_ms:
                raise StreamingProtocolError("session cannot expire before expires_at_ms")
            return self._terminate(SessionState.EXPIRED, "session.expired", {})

    def _terminate(self, state: SessionState, event_type: str, payload: dict) -> StreamEvent:
        self.state = state
        event = self._event(event_type, payload)
        self.release_resources()
        return event

    def events_after(self, cursor: int | ResumeCursor) -> tuple[StreamEvent, ...]:
        """Replay the immutable in-memory event suffix after an acknowledged cursor."""
        event_sequence = cursor.last_event_sequence if isinstance(cursor, ResumeCursor) else cursor
        with self._lock:
            if (isinstance(event_sequence, bool) or not isinstance(event_sequence, int)
                    or event_sequence < 0 or event_sequence > self.event_sequence):
                raise StreamingProtocolError("event cursor is outside the session history")
            return tuple(event for event in self._events if event.event_sequence > event_sequence)

    def _event(self, event_type: str, payload: dict) -> StreamEvent:
        if self.event_sequence >= self.limits.max_events_per_session:
            raise StreamingProtocolError("session event limit reached")
        self.event_sequence += 1
        event = StreamEvent(
            event_id=f"{self.session_id}:{self.event_sequence}",
            session_id=self.session_id,
            event_sequence=self.event_sequence,
            event_type=event_type,
            protocol_version=PROTOCOL_VERSION,
            payload=MappingProxyType(dict(payload)),
        )
        self._events.append(event)
        return event


class StreamingSessionRegistry:
    """Thread-safe in-memory tenant registry with an explicit concurrency ceiling.

    The tenant ID is supplied by the authenticated caller, never by a chunk or
    transcript envelope. Durable storage and transport-level resume are handled
    by the runtime integration layer.
    """

    def __init__(
        self,
        *,
        max_concurrent_sessions_per_tenant: int = 4,
        max_retained_sessions_per_tenant: int = 100,
        default_limits: StreamingLimits | None = None,
    ) -> None:
        if (isinstance(max_concurrent_sessions_per_tenant, bool)
                or not isinstance(max_concurrent_sessions_per_tenant, int)
                or not 1 <= max_concurrent_sessions_per_tenant <= MAX_CONCURRENT_SESSIONS):
            raise StreamingProtocolError(
                f"max_concurrent_sessions_per_tenant must be between 1 and {MAX_CONCURRENT_SESSIONS}"
            )
        if (isinstance(max_retained_sessions_per_tenant, bool)
                or not isinstance(max_retained_sessions_per_tenant, int)
                or not max_concurrent_sessions_per_tenant <= max_retained_sessions_per_tenant <= 1_000):
            raise StreamingProtocolError(
                "max_retained_sessions_per_tenant must be between the concurrency limit and 1000"
            )
        if default_limits is not None and not isinstance(default_limits, StreamingLimits):
            raise StreamingProtocolError("default_limits must be a StreamingLimits instance")
        self.max_concurrent_sessions_per_tenant = max_concurrent_sessions_per_tenant
        self.max_retained_sessions_per_tenant = max_retained_sessions_per_tenant
        self.default_limits = default_limits or StreamingLimits(
            max_concurrent_sessions=max_concurrent_sessions_per_tenant,
        )
        self._sessions: dict[tuple[str, str], StreamingSession] = {}
        self._lock = RLock()

    @staticmethod
    def _canonical_uuid(value: str, name: str) -> str:
        try:
            return str(UUID(value))
        except (ValueError, TypeError, AttributeError):
            raise StreamingProtocolError(f"{name} must be a UUID") from None

    def create_session(
        self,
        tenant_id: str,
        *,
        now_ms: int,
        limits: StreamingLimits | None = None,
        offered_protocol_versions: tuple[str, ...] | list[str] = (PROTOCOL_VERSION,),
    ) -> StreamingSession:
        tenant_id = self._canonical_uuid(tenant_id, "tenant_id")
        StreamingSession._validate_now(now_ms)
        negotiate_protocol_version(offered_protocol_versions)
        if limits is not None and not isinstance(limits, StreamingLimits):
            raise StreamingProtocolError("limits must be a StreamingLimits instance")
        selected_limits = limits or self.default_limits
        effective_concurrency = min(
            self.max_concurrent_sessions_per_tenant,
            selected_limits.max_concurrent_sessions,
        )
        if selected_limits.max_concurrent_sessions != effective_concurrency:
            selected_limits = StreamingLimits(
                max_chunk_bytes=selected_limits.max_chunk_bytes,
                max_chunk_duration_ms=selected_limits.max_chunk_duration_ms,
                max_session_duration_ms=selected_limits.max_session_duration_ms,
                max_concurrent_sessions=effective_concurrency,
                max_chunks_per_session=selected_limits.max_chunks_per_session,
                max_events_per_session=selected_limits.max_events_per_session,
            )
        tenant_limit = selected_limits.max_concurrent_sessions
        while True:
            self.expire_due(now_ms=now_ms)
            self._make_retention_room(tenant_id)
            retry_for_retention = False
            with self._lock:
                active_count = sum(
                    1 for (owner, _), session in self._sessions.items()
                    if owner == tenant_id and session.state not in {
                        SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.FAILED
                    }
                )
                if active_count >= tenant_limit:
                    raise StreamingSessionLimitExceeded(
                        "tenant concurrent streaming session limit reached"
                    )
                retained_count = sum(1 for owner, _ in self._sessions if owner == tenant_id)
                if retained_count >= self.max_retained_sessions_per_tenant:
                    retry_for_retention = True
                else:
                    identifier = str(uuid4())
                    key = (tenant_id, identifier)
                    if key in self._sessions:
                        raise StreamingProtocolError("session_id already exists for this tenant")
                    session = StreamingSession(
                        session_id=identifier,
                        created_at_ms=now_ms,
                        expires_at_ms=now_ms + selected_limits.max_session_duration_ms,
                        limits=selected_limits,
                    )
                    self._sessions[key] = session
                    return session
            if not retry_for_retention:
                raise StreamingSessionLimitExceeded("tenant retained streaming session limit reached")

    def _make_retention_room(self, tenant_id: str) -> None:
        terminal_states = {
            SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.FAILED,
        }
        while True:
            with self._lock:
                tenant_entries = [
                    (key, session) for key, session in self._sessions.items() if key[0] == tenant_id
                ]
            if len(tenant_entries) < self.max_retained_sessions_per_tenant:
                return
            removed = False
            for key, session in tenant_entries:
                with session._lock:
                    if session.state in terminal_states and not session._resources:
                        with self._lock:
                            if self._sessions.get(key) is session:
                                del self._sessions[key]
                                removed = True
                                break
            if not removed:
                raise StreamingSessionLimitExceeded("tenant retained streaming session limit reached")

    def get_session(self, tenant_id: str, session_id: str) -> StreamingSession:
        tenant_id = self._canonical_uuid(tenant_id, "tenant_id")
        session_id = self._canonical_uuid(session_id, "session_id")
        with self._lock:
            session = self._sessions.get((tenant_id, session_id))
            if session is None:
                raise StreamingSessionNotFound("streaming session was not found for this tenant")
            return session

    def remove_session(self, tenant_id: str, session_id: str) -> bool:
        """Remove a just-created session when durable registration fails."""
        tenant_id = self._canonical_uuid(tenant_id, "tenant_id")
        session_id = self._canonical_uuid(session_id, "session_id")
        key = (tenant_id, session_id)
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return False
            with session._lock:
                if session._resources:
                    return False
                del self._sessions[key]
                return True

    def accept_chunk(self, tenant_id: str, chunk: ChunkEnvelope, *, now_ms: int) -> str:
        if not isinstance(chunk, ChunkEnvelope):
            raise StreamingProtocolError("chunk must be a ChunkEnvelope")
        session = self.get_session(tenant_id, chunk.session_id)
        return session.accept_chunk(chunk, now_ms=now_ms)

    def cancel_session(self, tenant_id: str, session_id: str, *, now_ms: int) -> StreamEvent:
        return self.get_session(tenant_id, session_id).cancel(now_ms=now_ms)

    def complete_session(self, tenant_id: str, session_id: str, *, now_ms: int) -> StreamEvent:
        return self.get_session(tenant_id, session_id).complete(now_ms=now_ms)

    def fail_session(
        self, tenant_id: str, session_id: str, *, error_code: str, now_ms: int,
    ) -> StreamEvent:
        return self.get_session(tenant_id, session_id).fail(error_code=error_code, now_ms=now_ms)

    def partial_hypothesis(
        self, tenant_id: str, session_id: str, *, text: str, source_sequence: int, now_ms: int,
    ) -> StreamEvent:
        return self.get_session(tenant_id, session_id).partial_hypothesis(
            text=text, source_sequence=source_sequence, now_ms=now_ms,
        )

    def final_segment(
        self, tenant_id: str, session_id: str, *, segment_id: str, text: str,
        start_ms: int, end_ms: int, source_sequence: int, now_ms: int,
    ) -> StreamEvent:
        return self.get_session(tenant_id, session_id).final_segment(
            segment_id=segment_id, text=text, start_ms=start_ms, end_ms=end_ms,
            source_sequence=source_sequence, now_ms=now_ms,
        )

    def register_resource(
        self, tenant_id: str, session_id: str, resource: CloseableStreamingResource, *, now_ms: int,
    ) -> None:
        self.get_session(tenant_id, session_id).register_resource(resource, now_ms=now_ms)

    def events_after(
        self, tenant_id: str, session_id: str, cursor: int | ResumeCursor,
    ) -> tuple[StreamEvent, ...]:
        return self.get_session(tenant_id, session_id).events_after(cursor)

    def expire_due(self, *, now_ms: int) -> tuple[StreamEvent, ...]:
        StreamingSession._validate_now(now_ms)
        events: list[StreamEvent] = []
        failures: list[StreamingResourceReleaseError] = []
        with self._lock:
            sessions = tuple(self._sessions.values())
        terminal_states = {
            SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.FAILED,
        }
        for session in sessions:
            with session._lock:
                if session.state in terminal_states:
                    if session._resources:
                        try:
                            session.release_resources()
                        except StreamingResourceReleaseError as exc:
                            failures.append(exc)
                    continue
                if now_ms >= session.expires_at_ms:
                    try:
                        events.append(session.expire(now_ms=now_ms))
                    except StreamingResourceReleaseError as exc:
                        failures.append(exc)
        if failures:
            raise StreamingResourceReleaseError(sum(error.failed_count for error in failures))
        return tuple(events)

    def active_session_count(self, tenant_id: str, *, now_ms: int) -> int:
        tenant_id = self._canonical_uuid(tenant_id, "tenant_id")
        self.expire_due(now_ms=now_ms)
        with self._lock:
            return sum(
                1 for (owner, _), session in self._sessions.items()
                if owner == tenant_id and session.state not in {
                    SessionState.COMPLETED, SessionState.CANCELLED, SessionState.EXPIRED, SessionState.FAILED
                }
            )

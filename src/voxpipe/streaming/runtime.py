"""Bounded streaming ingress, provider cancellation and reconnect orchestration.

Audio payloads remain in a bounded process-local buffer. Session metadata and
immutable transcript events can be journaled durably; after a process restart,
the journal emits an explicit terminal event rather than silently accepting a
session whose provider task and in-memory audio have disappeared.
"""
from __future__ import annotations

import hashlib
import json
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
from threading import Condition, RLock
from typing import Any, Protocol

from .protocol import (
    ChunkEnvelope,
    ResumeCursor,
    StreamEvent,
    StreamingProtocolError,
    StreamingResourceReleaseError,
    StreamingSession,
    StreamingSessionRegistry,
    StreamingLimits,
)


class StreamingBackpressureError(StreamingProtocolError):
    """Retryable ingress rejection raised before a chunk cursor is advanced."""

    code = "STREAM_BACKPRESSURE"
    retryable = True

    def __init__(
        self,
        *,
        retry_after_ms: int,
        pending_chunks: int,
        pending_bytes: int,
        direction: str = "ingress",
        pending_events: int = 0,
    ):
        super().__init__(f"streaming {direction} buffer is at capacity")
        self.retry_after_ms = retry_after_ms
        self.pending_chunks = pending_chunks
        self.pending_bytes = pending_bytes
        self.direction = direction
        self.pending_events = pending_events


class StreamingBufferClosedError(StreamingProtocolError):
    code = "STREAM_BUFFER_CLOSED"


@dataclass(frozen=True)
class _BufferedChunk:
    lease_id: int
    envelope: ChunkEnvelope
    payload: bytes
    enqueued_at: float


class BufferReservation:
    """Capacity reservation that is committed only after protocol acceptance."""

    def __init__(self, buffer: "BoundedChunkBuffer", reservation_id: int):
        self._buffer = buffer
        self._reservation_id = reservation_id
        self._finished = False

    def commit(self) -> None:
        if self._finished:
            raise StreamingProtocolError("buffer reservation is already finished")
        self._buffer._commit(self._reservation_id)
        self._finished = True

    def cancel(self) -> None:
        if not self._finished:
            self._buffer._cancel_reservation(self._reservation_id)
            self._finished = True


class ChunkLease:
    """A bounded in-flight chunk; capacity is released only by ack or close."""

    def __init__(self, buffer: "BoundedChunkBuffer", item: _BufferedChunk):
        self._buffer = buffer
        self._item = item
        self.envelope = item.envelope
        self.payload = item.payload
        self.queue_wait_ms = max(0.0, (time.monotonic() - item.enqueued_at) * 1000)
        self._finished = False

    def ack(self) -> bool:
        if self._finished:
            return False
        released = self._buffer._ack(self._item.lease_id)
        self._finished = True
        return released

    def retry(self) -> bool:
        if self._finished:
            return False
        retried = self._buffer._retry(self._item.lease_id)
        self._finished = True
        return retried


@dataclass(frozen=True)
class _BufferedEvent:
    lease_id: int
    event: StreamEvent
    byte_length: int
    enqueued_at: float


class EventLease:
    """An immutable event held against bounded egress capacity until acknowledged."""

    def __init__(self, buffer: "BoundedEventBuffer", item: _BufferedEvent):
        self._buffer = buffer
        self._item = item
        self.event = item.event
        self.queue_wait_ms = max(0.0, (time.monotonic() - item.enqueued_at) * 1000)
        self._finished = False

    def ack(self) -> bool:
        if self._finished:
            return False
        released = self._buffer._ack(self._item.lease_id)
        self._finished = True
        return released

    def retry(self) -> bool:
        if self._finished:
            return False
        retried = self._buffer._retry(self._item.lease_id)
        self._finished = True
        return retried


class BoundedEventBuffer:
    """Bounded FIFO egress for immutable transcript and terminal events."""

    def __init__(
        self,
        *,
        max_events: int = 64,
        max_bytes: int = 1024 * 1024,
        retry_after_ms: int = 50,
    ) -> None:
        for name, value, minimum, maximum in (
            ("max_events", max_events, 1, 1024),
            ("max_bytes", max_bytes, 1, 16 * 1024 * 1024),
            ("retry_after_ms", retry_after_ms, 1, 10_000),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
                raise StreamingProtocolError(f"{name} must be between {minimum} and {maximum}")
        self.max_events = max_events
        self.max_bytes = max_bytes
        self.retry_after_ms = retry_after_ms
        self._pending: deque[_BufferedEvent] = deque()
        self._inflight: dict[int, _BufferedEvent] = {}
        self._items_by_id: dict[str, _BufferedEvent] = {}
        self._buffered_bytes = 0
        self._high_water_events = 0
        self._high_water_bytes = 0
        self._next_id = 1
        self._closed = False
        self._condition = Condition(RLock())

    @staticmethod
    def _event_size(event: StreamEvent) -> int:
        value = {
            "event_id": event.event_id,
            "session_id": event.session_id,
            "event_sequence": event.event_sequence,
            "event_type": event.event_type,
            "protocol_version": event.protocol_version,
            "payload": dict(event.payload),
        }
        return len(json.dumps(value, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8"))

    def publish(self, event: StreamEvent) -> str:
        if not isinstance(event, StreamEvent):
            raise StreamingProtocolError("egress item must be a StreamEvent")
        byte_length = self._event_size(event)
        if byte_length > self.max_bytes:
            raise StreamingProtocolError("event cannot fit within the configured egress byte limit")
        with self._condition:
            if self._closed:
                raise StreamingBufferClosedError("streaming egress buffer is closed")
            existing = self._items_by_id.get(event.event_id)
            if existing is not None:
                if existing.event != event:
                    raise StreamingProtocolError("event_id was reused with different event content")
                return "duplicate"
            if len(self._items_by_id) >= self.max_events or self._buffered_bytes + byte_length > self.max_bytes:
                raise StreamingBackpressureError(
                    retry_after_ms=self.retry_after_ms,
                    pending_chunks=0,
                    pending_bytes=self._buffered_bytes,
                    direction="egress",
                    pending_events=len(self._items_by_id),
                )
            lease_id = self._next_id
            self._next_id += 1
            item = _BufferedEvent(
                lease_id=lease_id,
                event=event,
                byte_length=byte_length,
                enqueued_at=time.monotonic(),
            )
            self._pending.append(item)
            self._items_by_id[event.event_id] = item
            self._buffered_bytes += byte_length
            self._high_water_events = max(self._high_water_events, len(self._items_by_id))
            self._high_water_bytes = max(self._high_water_bytes, self._buffered_bytes)
            self._condition.notify()
            return "accepted"

    def get(self, timeout: float | None = None) -> EventLease | None:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._condition:
            while not self._pending and not self._closed:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return None
                self._condition.wait(remaining)
            if not self._pending:
                return None
            item = self._pending.popleft()
            self._inflight[item.lease_id] = item
            return EventLease(self, item)

    def _ack(self, lease_id: int) -> bool:
        with self._condition:
            item = self._inflight.pop(lease_id, None)
            if item is None:
                return False
            self._items_by_id.pop(item.event.event_id, None)
            self._buffered_bytes = max(0, self._buffered_bytes - item.byte_length)
            self._condition.notify_all()
            return True

    def _retry(self, lease_id: int) -> bool:
        with self._condition:
            item = self._inflight.pop(lease_id, None)
            if item is None:
                return False
            if self._closed:
                self._items_by_id.pop(item.event.event_id, None)
                self._buffered_bytes = max(0, self._buffered_bytes - item.byte_length)
                self._condition.notify_all()
                return False
            self._pending.appendleft(item)
            self._condition.notify()
            return True

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._pending.clear()
            self._inflight.clear()
            self._items_by_id.clear()
            self._buffered_bytes = 0
            self._condition.notify_all()

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return {
                "closed": self._closed,
                "queued_events": len(self._pending),
                "inflight_events": len(self._inflight),
                "buffered_events": len(self._items_by_id),
                "buffered_bytes": self._buffered_bytes,
                "limits": {"max_events": self.max_events, "max_bytes": self.max_bytes},
                "high_water": {
                    "events": self._high_water_events,
                    "bytes": self._high_water_bytes,
                },
            }



class BoundedChunkBuffer:
    """Thread-safe FIFO with hard chunk, byte and audio-duration ceilings.

    The buffered counters include queued, reserved and in-flight payloads. A
    consumer must acknowledge a lease before capacity is returned, preventing
    a slow provider from moving unbounded data from the queue into worker memory.
    """

    def __init__(
        self,
        *,
        max_chunks: int = 8,
        max_bytes: int = 4 * 1024 * 1024,
        max_duration_ms: int = 8_000,
        retry_after_ms: int = 50,
    ) -> None:
        bounds = (
            ("max_chunks", max_chunks, 1, 256),
            ("max_bytes", max_bytes, 1, 64 * 1024 * 1024),
            ("max_duration_ms", max_duration_ms, 1, 60_000),
            ("retry_after_ms", retry_after_ms, 1, 10_000),
        )
        for name, value, minimum, maximum in bounds:
            if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
                raise StreamingProtocolError(f"{name} must be between {minimum} and {maximum}")
        self.max_chunks = max_chunks
        self.max_bytes = max_bytes
        self.max_duration_ms = max_duration_ms
        self.retry_after_ms = retry_after_ms
        self._pending: deque[_BufferedChunk] = deque()
        self._reserved: dict[int, tuple[int, int]] = {}
        self._reservation_items: dict[int, _BufferedChunk] = {}
        self._inflight: dict[int, _BufferedChunk] = {}
        self._buffered_chunks = 0
        self._buffered_bytes = 0
        self._buffered_duration_ms = 0
        self._high_water_chunks = 0
        self._high_water_bytes = 0
        self._high_water_duration_ms = 0
        self._next_id = 1
        self._closed = False
        self._condition = Condition(RLock())

    @staticmethod
    def _payload_bytes(envelope: ChunkEnvelope, payload: bytes | bytearray | memoryview) -> bytes:
        if not isinstance(payload, (bytes, bytearray, memoryview)):
            raise StreamingProtocolError("chunk payload must be bytes")
        data = bytes(payload)
        if len(data) != envelope.byte_length:
            raise StreamingProtocolError("chunk payload length does not match its envelope")
        if hashlib.sha256(data).hexdigest() != envelope.payload_sha256:
            raise StreamingProtocolError("chunk payload digest does not match its envelope")
        return data

    def _reserve(
        self,
        envelope: ChunkEnvelope,
        payload: bytes | bytearray | memoryview,
    ) -> BufferReservation:
        if not isinstance(envelope, ChunkEnvelope):
            raise StreamingProtocolError("chunk envelope is required")
        data = self._payload_bytes(envelope, payload)
        if len(data) > self.max_bytes or envelope.duration_ms > self.max_duration_ms:
            raise StreamingProtocolError("chunk cannot fit within the configured buffer limits")
        with self._condition:
            if self._closed:
                raise StreamingBufferClosedError("streaming buffer is closed")
            if (
                self._buffered_chunks >= self.max_chunks
                or self._buffered_bytes + len(data) > self.max_bytes
                or self._buffered_duration_ms + envelope.duration_ms > self.max_duration_ms
            ):
                raise StreamingBackpressureError(
                    retry_after_ms=self.retry_after_ms,
                    pending_chunks=self._buffered_chunks,
                    pending_bytes=self._buffered_bytes,
                )
            reservation_id = self._next_id
            self._next_id += 1
            self._reserved[reservation_id] = (len(data), envelope.duration_ms)
            self._buffered_chunks += 1
            self._buffered_bytes += len(data)
            self._buffered_duration_ms += envelope.duration_ms
            self._record_high_water()
            return BufferReservation(self, reservation_id)

    def _record_high_water(self) -> None:
        self._high_water_chunks = max(self._high_water_chunks, self._buffered_chunks)
        self._high_water_bytes = max(self._high_water_bytes, self._buffered_bytes)
        self._high_water_duration_ms = max(self._high_water_duration_ms, self._buffered_duration_ms)

    def _commit(self, reservation_id: int) -> None:
        with self._condition:
            reserved = self._reserved.pop(reservation_id, None)
            if reserved is None:
                raise StreamingBufferClosedError("buffer reservation is no longer available")
            if self._closed:
                self._release_counters(*reserved)
                raise StreamingBufferClosedError("streaming buffer closed before chunk commit")
            # The payload is attached by reserve_payload below; a reservation
            # stores the immutable item so commit never needs to copy audio.
            item = self._reservation_items.pop(reservation_id, None)
            if item is None:
                self._release_counters(*reserved)
                raise StreamingProtocolError("buffer reservation has no payload")
            self._pending.append(item)
            self._condition.notify()

    def _release_counters(self, byte_length: int, duration_ms: int) -> None:
        self._buffered_chunks = max(0, self._buffered_chunks - 1)
        self._buffered_bytes = max(0, self._buffered_bytes - byte_length)
        self._buffered_duration_ms = max(0, self._buffered_duration_ms - duration_ms)

    def _cancel_reservation(self, reservation_id: int) -> None:
        with self._condition:
            reserved = self._reserved.pop(reservation_id, None)
            self._reservation_items.pop(reservation_id, None)
            if reserved is not None:
                self._release_counters(*reserved)
                self._condition.notify_all()

    def reserve_payload(
        self,
        envelope: ChunkEnvelope,
        payload: bytes | bytearray | memoryview,
    ) -> BufferReservation:
        """Reserve capacity and retain the payload until the reservation is committed."""
        data = self._payload_bytes(envelope, payload)
        reservation = self._reserve(envelope, data)
        with self._condition:
            if reservation._reservation_id not in self._reserved:
                raise StreamingBufferClosedError("buffer reservation is no longer available")
            self._reservation_items[reservation._reservation_id] = _BufferedChunk(
                lease_id=reservation._reservation_id,
                envelope=envelope,
                payload=data,
                enqueued_at=time.monotonic(),
            )
        return reservation

    def get(self, timeout: float | None = None) -> ChunkLease | None:
        deadline = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self._condition:
            while not self._pending and not self._closed:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return None
                self._condition.wait(remaining)
            if not self._pending:
                return None
            item = self._pending.popleft()
            self._inflight[item.lease_id] = item
            return ChunkLease(self, item)

    def _ack(self, lease_id: int) -> bool:
        with self._condition:
            item = self._inflight.pop(lease_id, None)
            if item is None:
                return False
            self._release_counters(len(item.payload), item.envelope.duration_ms)
            self._condition.notify_all()
            return True

    def _retry(self, lease_id: int) -> bool:
        with self._condition:
            item = self._inflight.pop(lease_id, None)
            if item is None:
                return False
            if self._closed:
                self._release_counters(len(item.payload), item.envelope.duration_ms)
                self._condition.notify_all()
                return False
            self._pending.appendleft(item)
            self._condition.notify()
            return True

    def close(self) -> None:
        """Cancel queued/in-flight audio and wake blocked consumers."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._pending.clear()
            self._inflight.clear()
            self._reserved.clear()
            self._reservation_items.clear()
            self._buffered_chunks = 0
            self._buffered_bytes = 0
            self._buffered_duration_ms = 0
            self._condition.notify_all()

    def snapshot(self) -> dict[str, Any]:
        with self._condition:
            return {
                "closed": self._closed,
                "queued_chunks": len(self._pending),
                "inflight_chunks": len(self._inflight),
                "reserved_chunks": len(self._reserved),
                "buffered_chunks": self._buffered_chunks,
                "buffered_bytes": self._buffered_bytes,
                "buffered_duration_ms": self._buffered_duration_ms,
                "limits": {
                    "max_chunks": self.max_chunks,
                    "max_bytes": self.max_bytes,
                    "max_duration_ms": self.max_duration_ms,
                },
                "high_water": {
                    "chunks": self._high_water_chunks,
                    "bytes": self._high_water_bytes,
                    "duration_ms": self._high_water_duration_ms,
                },
            }



class StreamingProcessor(Protocol):
    """Provider-neutral processor contract; implementations own provider handles."""

    def process_chunk(
        self,
        session: StreamingSession,
        chunk: ChunkEnvelope,
        payload: bytes,
        *,
        now_ms: int,
    ) -> tuple[StreamEvent, ...]:
        ...


class StreamingRuntime:
    """Compose the versioned session protocol with bounded ingress and a durable journal."""

    def __init__(
        self,
        *,
        registry: StreamingSessionRegistry | None = None,
        journal: Any | None = None,
        max_pending_chunks: int = 8,
        max_pending_bytes: int = 4 * 1024 * 1024,
        max_pending_duration_ms: int = 8_000,
        max_egress_events: int = 64,
        max_egress_bytes: int = 1024 * 1024,
        max_provider_workers: int = 4,
    ) -> None:
        if isinstance(max_provider_workers, bool) or not isinstance(max_provider_workers, int) or not 1 <= max_provider_workers <= 64:
            raise StreamingProtocolError("max_provider_workers must be between 1 and 64")
        self.registry = registry or StreamingSessionRegistry()
        self.journal = journal
        self.max_pending_chunks = max_pending_chunks
        self.max_pending_bytes = max_pending_bytes
        self.max_pending_duration_ms = max_pending_duration_ms
        self.max_egress_events = max_egress_events
        self.max_egress_bytes = max_egress_bytes
        self._buffers: dict[tuple[str, str], BoundedChunkBuffer] = {}
        self._event_buffers: dict[tuple[str, str], BoundedEventBuffer] = {}
        self._session_locks: dict[tuple[str, str], RLock] = {}
        self._provider_executor = ThreadPoolExecutor(
            max_workers=max_provider_workers, thread_name_prefix="voxpipe-stream-provider",
        )
        self._lock = RLock()

    @staticmethod
    def _key(tenant_id: str, session_id: str) -> tuple[str, str]:
        return (
            StreamingSessionRegistry._canonical_uuid(tenant_id, "tenant_id"),
            StreamingSessionRegistry._canonical_uuid(session_id, "session_id"),
        )

    def create_session(
        self,
        tenant_id: str,
        *,
        now_ms: int,
        limits: StreamingLimits | None = None,
        offered_protocol_versions: tuple[str, ...] | list[str] = ("1.0.0",),
    ) -> StreamingSession:
        session = self.registry.create_session(
            tenant_id,
            now_ms=now_ms,
            limits=limits,
            offered_protocol_versions=offered_protocol_versions,
        )
        buffer = BoundedChunkBuffer(
            max_chunks=self.max_pending_chunks,
            max_bytes=self.max_pending_bytes,
            max_duration_ms=self.max_pending_duration_ms,
        )
        event_buffer = BoundedEventBuffer(
            max_events=self.max_egress_events,
            max_bytes=self.max_egress_bytes,
        )
        try:
            if self.journal is not None:
                self.journal.create_session(tenant_id, session)
            self.registry.register_resource(tenant_id, session.session_id, buffer, now_ms=now_ms)
            self.registry.register_resource(tenant_id, session.session_id, event_buffer, now_ms=now_ms)
        except Exception:
            buffer.close()
            event_buffer.close()
            self.registry.remove_session(tenant_id, session.session_id)
            raise
        key = self._key(tenant_id, session.session_id)
        with self._lock:
            self._buffers[key] = buffer
            self._event_buffers[key] = event_buffer
            self._session_locks[key] = RLock()
        return session

    def register_provider_resource(
        self,
        tenant_id: str,
        session_id: str,
        resource: Any,
        *,
        now_ms: int,
    ) -> None:
        if not callable(getattr(resource, "close", None)):
            raise StreamingProtocolError("provider resource must expose close()")
        key = self._key(tenant_id, session_id)
        with self._lock:
            session_lock = self._session_locks.get(key)
        if session_lock is None:
            raise StreamingBufferClosedError("streaming session has no active runtime state")
        with session_lock:
            self.registry.register_resource(tenant_id, session_id, resource, now_ms=now_ms)

    def submit_chunk(
        self,
        tenant_id: str,
        chunk: ChunkEnvelope,
        payload: bytes | bytearray | memoryview,
        *,
        now_ms: int,
    ) -> str:
        session = self.registry.get_session(tenant_id, chunk.session_id)
        key = self._key(tenant_id, session.session_id)
        with self._lock:
            buffer = self._buffers.get(key)
            session_lock = self._session_locks.get(key)
        if buffer is None or session_lock is None:
            raise StreamingBufferClosedError("streaming session has no active ingress buffer")
        with session_lock:
            if session.classify_chunk(chunk, now_ms=now_ms) == "duplicate":
                return "duplicate"
            reservation = buffer.reserve_payload(chunk, payload)
            try:
                if self.journal is not None:
                    persisted = self.journal.persist_chunk(tenant_id, chunk, now_ms=now_ms)
                    if persisted == "duplicate":
                        reservation.cancel()
                        raise StreamingProtocolError("durable and in-memory chunk cursors diverged")
                result = session.accept_chunk(chunk, now_ms=now_ms)
                if result == "duplicate":
                    reservation.cancel()
                    return result
                reservation.commit()
                return result
            except Exception:
                reservation.cancel()
                raise

    def take_chunk(
        self,
        tenant_id: str,
        session_id: str,
        *,
        timeout: float | None = None,
    ) -> ChunkLease | None:
        key = self._key(tenant_id, session_id)
        with self._lock:
            buffer = self._buffers.get(key)
        if buffer is None:
            raise StreamingBufferClosedError("streaming session has no active ingress buffer")
        return buffer.get(timeout)

    def buffer_snapshot(self, tenant_id: str, session_id: str) -> dict[str, Any]:
        key = self._key(tenant_id, session_id)
        with self._lock:
            buffer = self._buffers.get(key)
        if buffer is None:
            raise StreamingBufferClosedError("streaming session has no active ingress buffer")
        return buffer.snapshot()

    def take_event(
        self,
        tenant_id: str,
        session_id: str,
        *,
        timeout: float | None = None,
    ) -> EventLease | None:
        key = self._key(tenant_id, session_id)
        with self._lock:
            buffer = self._event_buffers.get(key)
        if buffer is None:
            raise StreamingBufferClosedError("streaming session has no active egress buffer")
        return buffer.get(timeout)

    def event_buffer_snapshot(self, tenant_id: str, session_id: str) -> dict[str, Any]:
        key = self._key(tenant_id, session_id)
        with self._lock:
            buffer = self._event_buffers.get(key)
        if buffer is None:
            raise StreamingBufferClosedError("streaming session has no active egress buffer")
        return buffer.snapshot()

    def _publish_event(self, tenant_id: str, session_id: str, event: StreamEvent) -> str:
        key = self._key(tenant_id, session_id)
        with self._lock:
            buffer = self._event_buffers.get(key)
        if buffer is None:
            raise StreamingBufferClosedError("streaming session has no active egress buffer")
        return buffer.publish(event)

    def emit_partial(
        self,
        tenant_id: str,
        session_id: str,
        *,
        text: str,
        source_sequence: int,
        now_ms: int,
    ) -> StreamEvent:
        session = self.registry.get_session(tenant_id, session_id)
        key = self._key(tenant_id, session_id)
        with self._lock:
            session_lock = self._session_locks.get(key)
        if session_lock is None:
            raise StreamingBufferClosedError("streaming session has no active runtime state")
        with session_lock:
            event = session.partial_hypothesis(
                text=text, source_sequence=source_sequence, now_ms=now_ms,
            )
            if self.journal is not None:
                self.journal.persist_event(tenant_id, event)
            self._publish_event(tenant_id, session_id, event)
            return event

    def emit_final(
        self,
        tenant_id: str,
        session_id: str,
        *,
        segment_id: str,
        text: str,
        start_ms: int,
        end_ms: int,
        source_sequence: int,
        now_ms: int,
    ) -> StreamEvent:
        session = self.registry.get_session(tenant_id, session_id)
        key = self._key(tenant_id, session_id)
        with self._lock:
            session_lock = self._session_locks.get(key)
        if session_lock is None:
            raise StreamingBufferClosedError("streaming session has no active runtime state")
        with session_lock:
            event = session.final_segment(
                segment_id=segment_id, text=text, start_ms=start_ms, end_ms=end_ms,
                source_sequence=source_sequence, now_ms=now_ms,
            )
            if self.journal is not None:
                self.journal.persist_event(tenant_id, event)
            self._publish_event(tenant_id, session_id, event)
            return event

    def process_next(
        self,
        tenant_id: str,
        session_id: str,
        processor: StreamingProcessor,
        *,
        now_ms: int,
        timeout: float | None = None,
        provider_timeout_seconds: float = 30.0,
    ) -> tuple[StreamEvent, ...] | None:
        if provider_timeout_seconds <= 0:
            raise StreamingProtocolError("provider_timeout_seconds must be positive")
        lease = self.take_chunk(tenant_id, session_id, timeout=timeout)
        if lease is None:
            return None
        session = self.registry.get_session(tenant_id, session_id)
        future = self._provider_executor.submit(
            processor.process_chunk, session, lease.envelope, lease.payload, now_ms=now_ms,
        )
        try:
            events = tuple(future.result(timeout=provider_timeout_seconds))
            if session.state.value in {"completed", "cancelled", "expired", "failed"}:
                raise StreamingProtocolError("session became terminal while provider work was running")
            for event in events:
                if self.journal is not None:
                    self.journal.persist_event(tenant_id, event)
            for event in events:
                self._publish_event(tenant_id, session_id, event)
            return events
        except StreamingBackpressureError:
            # The event is already durable/session-visible; the client can replay
            # from its last acknowledged event cursor after draining egress.
            raise
        except FutureTimeoutError:
            future.cancel()
            try:
                event = session.fail(error_code="STREAM_PROVIDER_TIMEOUT", now_ms=now_ms)
            except (StreamingResourceReleaseError, StreamingProtocolError):
                recent = session.events_after(session.event_sequence - 1)
                if not recent:
                    raise
                event = recent[0]
            if self.journal is not None:
                self.journal.persist_event(tenant_id, event)
            raise StreamingProtocolError("stream provider timed out") from None
        except Exception:
            try:
                event = session.fail(error_code="STREAM_PROCESSING_FAILED", now_ms=now_ms)
            except (StreamingResourceReleaseError, StreamingProtocolError):
                recent = session.events_after(session.event_sequence - 1)
                if not recent:
                    raise
                event = recent[0]
            if self.journal is not None:
                self.journal.persist_event(tenant_id, event)
            raise StreamingProtocolError("stream processor failed") from None
        finally:
            lease.ack()

    def cancel_session(self, tenant_id: str, session_id: str, *, now_ms: int) -> StreamEvent:
        session = self.registry.get_session(tenant_id, session_id)
        key = self._key(tenant_id, session_id)
        with self._lock:
            session_lock = self._session_locks.get(key)
        if session_lock is None:
            raise StreamingBufferClosedError("streaming session has no active runtime state")
        with session_lock:
            try:
                event = session.cancel(now_ms=now_ms)
            except StreamingResourceReleaseError:
                event = session.events_after(session.event_sequence - 1)[0]
                if self.journal is not None:
                    self.journal.persist_event(tenant_id, event)
                raise
            if self.journal is not None:
                self.journal.persist_event(tenant_id, event)
            return event

    def complete_session(self, tenant_id: str, session_id: str, *, now_ms: int) -> StreamEvent:
        session = self.registry.get_session(tenant_id, session_id)
        key = self._key(tenant_id, session_id)
        with self._lock:
            session_lock = self._session_locks.get(key)
        if session_lock is None:
            raise StreamingBufferClosedError("streaming session has no active runtime state")
        with session_lock:
            try:
                event = session.complete(now_ms=now_ms)
            except StreamingResourceReleaseError:
                event = session.events_after(session.event_sequence - 1)[0]
                if self.journal is not None:
                    self.journal.persist_event(tenant_id, event)
                raise
            if self.journal is not None:
                self.journal.persist_event(tenant_id, event)
            return event


    def close(self) -> None:
        """Wait for provider workers after callers have cancelled active sessions."""
        self._provider_executor.shutdown(wait=True, cancel_futures=True)

    def reconnect(
        self,
        tenant_id: str,
        session_id: str,
        cursor: int | ResumeCursor,
        *,
        now_ms: int,
    ) -> tuple[tuple[StreamEvent, ...], ResumeCursor]:
        if self.journal is not None:
            return self.journal.reconnect(tenant_id, session_id, cursor, now_ms=now_ms)
        session = self.registry.get_session(tenant_id, session_id)
        return session.events_after(cursor), session.resume_cursor

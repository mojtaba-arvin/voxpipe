# Real-time Streaming Protocol v1

## Versioned contracts and negotiated limits

Protocol v1 defines three JSON contracts:

- `streaming-session.v1.schema.json`: session identity, lifecycle timestamps, state and negotiated limits.
- `streaming-chunk.v1.schema.json`: one metadata envelope per audio chunk; audio bytes remain on the transport and are never embedded in JSON.
- `streaming-event.v1.schema.json`: ordered provisional, final and terminal session events.

A client offers its supported protocol versions during session creation; the server selects the newest mutually supported version and fails closed before allocating resources when no version overlaps. V1 currently negotiates only `1.0.0`. The server assigns each session a UUID identity, explicit state, creation/expiry timestamps and bounded limits. The maximum session duration is one hour. V1 accepts PCM or WAV chunks up to 1 MiB and 1,000 ms, with at most 36,000 accepted chunks and 10,000 events per session by default (hard ceilings: 36,000 chunks and 100,000 events). The default tenant concurrency ceiling is four active sessions; the optional v1 `max_concurrent_sessions` limit is additive for older session-schema consumers, may be lower, and is capped at 100. One event slot is reserved for a terminal lifecycle event. Terminal sessions cannot accept additional chunks or transcript events.

The authenticated caller supplies the tenant identity to `StreamingSessionRegistry`; tenant identity is never trusted from a chunk or event payload. The registry enforces per-tenant concurrent-session limits atomically and returns the same not-found result for unknown and cross-tenant session IDs. The in-memory registry retains at most 1,000 session records per tenant, pruning only terminal sessions whose resources have been released; it fails closed rather than evicting an active or unclosed session.

## Chunk ordering and replay

Each chunk envelope carries protocol version, session ID, chunk UUID, zero-based sequence, source start time, duration, byte length, SHA-256 digest and content type. The next accepted sequence is exact and monotonic. The transport adapter must verify the received byte length and SHA-256 digest against the envelope before passing the envelope to the state machine; the metadata-only state machine does not claim to hash audio bytes it never receives.

A duplicate is idempotent only when the complete envelope matches the previously accepted envelope. Reusing a chunk UUID at another sequence, reusing a sequence with changed metadata or digest, out-of-order sequences, timestamp regressions, overlap, foreign-session chunks and oversized chunks are rejected.

A reconnecting client resumes from `ResumeCursor`: `next_chunk_sequence`, `last_event_sequence` and `transcript_revision`. `events_after(cursor)` returns the ordered immutable event suffix, allowing clients to deduplicate by the stable `session_id:event_sequence` event ID. Durable cursor persistence and transport-level replay across process restarts are handled by Issue #619.

## Transcript events

Partial hypotheses are provisional and explicitly marked `immutable=false`. Final segments are immutable, reference an accepted source chunk, and their time interval must be contained within that chunk. Each final segment ID is unique and receives a monotonically increasing transcript revision. A correction must use a new segment ID and revision, never mutate an earlier final segment.

Event sequence numbers are strictly increasing within a session. The event schema includes `session.completed`, `session.cancelled`, `session.expired` and `session.failed` terminal events. Failure events carry only a stable uppercase error code, not provider messages, secrets or raw payloads.

## Cancellation, expiry and resource ownership

Provider stream handles, temporary buffers and storage handles can be registered as closeable session-owned resources. Completion, cancellation, expiry and failure all transition the session to a terminal state, emit one terminal event and attempt to close every registered resource. A failed close does not prevent other resources from being released; failed handles remain registered for an explicit cleanup retry. The registry's expiry sweep also retries cleanup for terminal sessions.

The protocol state machine and tenant-scoped in-memory registry define deterministic lifecycle and cleanup semantics. Durable session persistence, network transport, bounded backpressure and reconnect integration remain implementation work for Issue #619 and parent #606.

## Privacy and tenant boundary

Audio bytes and transcript content must not appear in routine logs or metrics. Resource ownership is explicit and terminal cleanup is observable through typed errors without exposing underlying provider/storage exception text. This protocol does not authorize provider egress; configured provider policy and spend controls remain separate.

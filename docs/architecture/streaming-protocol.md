# Real-time Streaming Protocol v1

## Session and transport

Protocol v1 sessions have a UUID identity, explicit state, creation/expiry timestamps, and negotiated bounded limits. The maximum session duration is one hour. A session is terminal after completion, cancellation, expiry, or failure; terminal sessions cannot accept additional chunks or transcript events.

Audio bytes travel on the streaming transport, not inside JSON event envelopes. Each chunk envelope carries a session ID, chunk UUID, zero-based sequence, source start time, duration, byte length, SHA-256 digest and content type. V1 accepts PCM or WAV metadata, chunks up to 1 MiB and up to 1,000 ms.

## Ordering and replay

The next accepted chunk sequence is exact and monotonic. A repeated sequence with the same digest is idempotently recognized as a duplicate; the same sequence with a different digest is rejected. Out-of-order sequences, timestamp regressions, overlap, foreign-session chunks and oversized chunks are rejected. Reconnect resumes from the next expected sequence; clients must not silently restart sequence numbering.

## Transcript events

Partial hypotheses are provisional and explicitly marked immutable=false. Final segments are immutable, reference an accepted source chunk and receive a monotonically increasing transcript revision. A later correction must be a new revision, not an in-place mutation. Event sequence numbers are strictly increasing within a session.

## Cancellation, expiry and recovery

Cancellation and expiry are terminal state transitions. Runtime adapters must propagate cancellation to provider work and release session-owned buffers, provider handles and temporary storage. The pure state machine in this change defines deterministic protocol semantics; durable persistence, network transport, bounded backpressure, reconnect integration and resource-release integration remain implementation work for Issue #619 and the parent #606.

## Privacy and tenant boundary

Tenant identity is established by authenticated session creation and is not accepted from chunk/event payloads. Audio bytes and transcript content must not appear in routine logs or metrics. This protocol does not authorize provider egress; configured provider policy and spend controls remain separate.

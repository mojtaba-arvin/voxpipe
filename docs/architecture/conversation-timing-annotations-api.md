# Conversation Timing Annotations API

The authenticated endpoint is:

`GET /v1/transcripts/{transcript_id}/timing-annotations`

It requires the `transcript:read` scope. Tenant identity is derived only from the verified bearer principal. The endpoint never accepts a tenant ID.

Supported query parameters:
- `revision`: positive immutable transcript revision; omitted selects the latest revision.
- `type`: `pause`, `overlap`, or `response_latency`.
- `speaker_id`: conversation-local speaker UUID.
- `start_ms` / `end_ms`: half-open interval overlap filter.
- `limit` / `offset`: bounded pagination (limit 1–100; offset 0–10,000).

The v1 conversation identifier is the stable transcript ID. Each transcript segment becomes a turn; overlapping segments for the same assigned speaker are coalesced, and overlapping cross-speaker turns receive a deterministic overlap group. All intervals are integer milliseconds and half-open.

Pause annotations use a 300 ms minimum same-speaker gap. Global silence is a 300 ms or longer gap between consecutive turns. Response latency is available only for adjacent, assigned, different speakers, with no overlap, a clip duration of at least 1,000 ms, and a gap no greater than 10,000 ms. Unknown speakers, overlap and excessive gaps return unavailable states. Cross-speaker overlap is reported as a temporal fact only, never as proof of intent to interrupt. The overlap kind distinguishes simultaneous starts from a later speaker entering before the current turn ends; the latter is an interruption candidate, not an intent claim.

Every annotation includes algorithm/version, derivation, immutable transcript revision, source turn/segment IDs and revision-bound evidence references. Confidence is null and explicitly marked not_calibrated; availability indicates input sufficiency, not a probability. Successful reads are audited. Synthetic fixtures establish deterministic behavior only; they do not prove natural-conversation accuracy.

## Conversation timeline endpoint

The authenticated timeline endpoint is:

`GET /v1/transcripts/{transcript_id}/conversation-timeline`

It uses the same transcript:read tenant boundary and immutable revision selection. The v1 conversation ID equals the stable transcript ID. It supports speaker and half-open time-range filters plus bounded pagination (limit 1–500; offset 0–10,000). Each returned turn includes its source segment IDs and revision-bound evidence references. A transcript with no speech segments returns an empty timeline page rather than fabricated turns or a missing-transcript error.

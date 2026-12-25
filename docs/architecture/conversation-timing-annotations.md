# Conversation Timing Annotations

## Purpose and boundaries

Timing annotations are derived from a single validated, immutable conversation-timeline revision. They describe observable temporal relationships only. An overlap is not proof of an interruption's intent; the API must not infer emotion, intent, personality, or demographic characteristics from timing.

## Version 1 measurements

All values are integer milliseconds relative to the source audio and use half-open intervals. Each result carries the transcript ID and immutable revision, algorithm name/version, derivation, source turn IDs, and source segment IDs. Confidence is explicitly null with confidence_state=not_calibrated; availability means the required timing inputs exist, not that a calibrated probability is available.

- **Pause:** a same-speaker gap between consecutive assigned turns. The default minimum reportable pause is 300 ms. Unknown/unassigned speakers are not used to infer speaker-specific pauses.
- **Silence:** a global gap of at least 300 ms between consecutive transcript turns, regardless of speaker assignment. V1 labels this a transcript-gap proxy, not frame-level VAD-confirmed silence; the repository does not persist frame-level VAD intervals.
- **Overlap:** the intersection of two overlapping turns from different assigned speakers. It is labelled temporal-overlap-only, not as an intentional interruption. A later overlapping entry is distinguished from simultaneous starts as an interruption candidate only.
- **Response latency:** the gap from the end of one turn to the start of the immediately following turn by a different assigned speaker. A result is available only when the turns do not overlap and the gap is at most 10,000 ms. Unknown speakers, overlap, clips shorter than 1,000 ms, and excessive gaps produce an explicit unavailable result with a reason code; they are never converted to a fabricated latency.

The derivation is deterministic for the same timeline and configuration. Annotation IDs are stable canonical identifiers over the source revision, annotation type, interval, and ordered source turn IDs; Python and Go implementations use the same format. Configuration bounds must be positive integers.

## Evidence and claims

Every annotation links to its source turns and segment IDs; callers must resolve those IDs through the tenant-authorized evidence API. Synthetic fixtures establish algorithmic behavior only. They do not establish natural-conversation accuracy, speaker-intent detection, or general language quality.

## Implementation boundary

The pure deterministic derivation layer is implemented in voxpipe.speech.annotations. HTTP exposure, authenticated pagination, audit events, and PostgreSQL tenant-scoped retrieval remain part of the API integration acceptance criteria and must be completed before Issue #611 can close.

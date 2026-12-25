# Conversation Timeline Contract

## Scope and ownership

The conversation timeline is a generic VoxPipe capability over immutable transcript revisions and conversation-local speaker identities. It does not identify real people and does not infer emotion, intent, personality, or demographic traits. Consumers own product-specific interpretation and presentation.

## Version 1 contract

The schema at contracts/schemas/conversation-timeline.v1.schema.json defines the public JSON Schema Draft 2020-12 payload. All timestamps are integer milliseconds relative to the source audio, with half-open intervals [start_ms, end_ms). Every timeline binds to one asset, transcript ID, and immutable transcript revision. Provenance repeats the source revision and audio digest so stale or mismatched derived artifacts can be rejected.

Each turn links to one or more source transcript segment IDs. A speaker is either explicitly assigned to a conversation-local speaker UUID, explicitly unknown, or explicitly unassigned. Unknown identity is not inferred from neighboring turns. Confidence is optional and, when present, is a finite value in [0, 1]; it is not automatically a calibrated probability.

## Ordering and overlap

Turns are globally sorted by start_ms. Within one known speaker stream, intervals are monotonic and non-overlapping. Turns from different speakers may overlap. Every overlapping cross-speaker pair must share a non-null overlap_group_id; an overlap group must contain at least two turns and each member must overlap another member. The contract never flattens simultaneous speech into an artificial sequential order.

## Validation boundary

JSON Schema enforces payload shape and primitive constraints. voxpipe.speech.conversation.validate_conversation_timeline enforces cross-field rules, source revision identity, duration bounds, source speaker/segment references when supplied, stream ordering and overlap-group consistency. The caller must load the transcript and its segment/speaker IDs under authenticated tenant scope before validation. A valid timeline is not evidence of diarization accuracy on natural conversation; synthetic fixtures establish deterministic contract behavior only.

## Compatibility

The schema ID is urn:voxpipe:schema:conversation-timeline:1.0.0. Additive optional fields require compatibility review. Breaking semantic or type changes require a new major schema version. The contract contains no tenant ID, raw transcript text, audio bytes, provider credentials, or public storage URL.

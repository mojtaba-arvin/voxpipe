# VoxPipe Contracts

## Schema format

Version 1 contracts use JSON Schema Draft 2020-12. Schema identifiers are stable URNs and schema versions are explicit in payloads.

- `schemas/audio-asset.v1.schema.json`: immutable media asset metadata, integrity, storage reference, and asset lifecycle.
- `schemas/ingestion-session.v1.schema.json`: batch/stream ingestion lifecycle, idempotency, upload progress, and result/failure reference.
- `examples/*.valid.json`: canonical fixtures used by automated schema tests.

## Boundary rules

- A tenant identifier is mandatory in internal records. It must be derived from authenticated identity at the service boundary, never trusted from an untrusted client payload.
- `object_key` is an opaque storage reference, not a public URL or signed URL.
- Do not place credentials, signed URLs, raw transcript content, or audio bytes in these records.
- The asset describes the media object; the session describes the attempt/lifecycle to ingest it. A session may fail without creating an asset.
- The same asset may be referenced by later processing jobs; the asset itself is not a transcription job.
- Media hints are untrusted declarations. The ingestion validator must inspect the actual file/container and derive authoritative media properties.
- A successful session must reference an accepted asset. The schema checks presence; the application state machine must enforce that the referenced asset is actually accepted and belongs to the same tenant.
- `stream` is a reserved contract mode. This schema does not imply that a real-time streaming transport is implemented.

## Lifecycle guidance

Session transitions are constrained by the application state machine:

```text
created -> receiving -> finalizing -> queued -> processing -> completed
   |           |            |          |           |
   +-----------+------------+----------+-----------+-> failed
   +-----------+------------+----------+-----------+-> cancelled
   +-----------+------------+----------+-----------+-> expired
```

Terminal states are `completed`, `failed`, `cancelled`, and `expired`. A terminal session must not silently return to an active state; retries create a new session and use idempotency to prevent duplicate asset creation.

## Compatibility

- Additive optional fields are preferred.
- Breaking semantic or type changes require a new schema major version.
- Consumers must reject unsupported major versions and tolerate unknown additive fields only when the schema policy permits them.
- Every persisted record and processing job must retain the schema version used at creation.


- `schemas/transcript.v1.schema.json` — canonical provider-neutral transcript, timing, speaker, confidence, and provenance contract.
- `schemas/conversation-timeline.v1.schema.json` — revision-bound, overlap-aware conversation turns with explicit unknown-speaker and overlap-group semantics.

- `schemas/structured-intelligence.v1.schema.json` — typed entity, event, topic, relation, and action-item claims with exact segment character evidence and extractor provenance.

Structured claims are not accepted on schema validity alone. The application must load the referenced immutable transcript revision under authenticated tenant scope and run the evidence validator; quotes must match the exact character offsets. Model output is untrusted data, never executable instructions. The schema intentionally carries no tenant identifier; tenant isolation belongs to the persistence/query boundary.

- `schemas/webhook-event.v1.schema.json`: versioned, privacy-minimized webhook event envelope.

## HTTP Consumer API

- `openapi/ingestion.v1.yaml`: canonical OpenAPI 3.1 contract for ingestion, durable job status, tenant-safe metadata/search, optional hybrid retrieval, operational aggregates, and health probes.
- `openapi/conversation.v1.yaml`: authenticated conversation timeline and timing-annotation endpoints, with revision-bound evidence references, bounded filters and pagination.
- `openapi/speech-assessment.v1.yaml`: authenticated transcript speech-assessment endpoint, feature normalization, provider provenance and explicit capability abstentions.
- `openapi/webhooks.v1.yaml`: tenant-scoped subscription lifecycle, secret rotation, polling fallback and safe delivery-test endpoints.
- `examples/webhook-event.valid.json`: canonical versioned webhook event fixture.
- `schemas/speech-assessment-evaluation.v1.schema.json`: aggregate-only synthetic evaluation output with deterministic run identity and privacy/claim boundaries.
- `examples/consumer-api.md`: end-to-end independent-consumer example for create, upload, finalize, and status polling.
- The API derives tenant identity from the verified bearer principal. Public response schemas do not expose private storage references or tenant IDs.

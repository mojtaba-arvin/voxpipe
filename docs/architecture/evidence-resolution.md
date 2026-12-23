# Evidence resolution API

VoxPipe uses one canonical, versioned `EvidenceReference` for structured extraction claims, lexical transcript search and hybrid retrieval hits.

## Reference semantics

- `transcript_id` and `transcript_revision` identify one immutable transcript revision; the resolver never substitutes a latest revision.
- `segment_id` must belong to that exact revision.
- `start_char` is inclusive and `end_char` exclusive, measured in Unicode code points within the segment text. `quote` must exactly equal that source slice.
- Optional `word_start_index` / `word_end_index` form a zero-based half-open word range. When present, both are required, must cover exactly the words in the quoted span, and their timing is resolved from immutable transcript word rows. Without word indexes, the resolved time range is the full segment interval; character offsets alone do not claim word-level timing precision.
- Audio time ranges are half-open `[start_ms, end_ms)` intervals on the source asset's millisecond timebase.

## Resolve a reference

`POST /v1/evidence/resolve` requires the existing `transcript:read` scope. The tenant is derived exclusively from the authenticated principal. The request accepts no tenant ID, storage key, object URL or filesystem path.

The resolver validates the exact transcript and segment, source digest, media duration, retention deadline, erasure ledger and applicable legal holds in a tenant-scoped PostgreSQL transaction. Expired, erased, deleting, deleted or otherwise unavailable sources return `410 EVIDENCE_UNAVAILABLE`. Active legal holds are re-checked as preservation controls and do not independently deny an otherwise authorized read. A reference that does not match the immutable source returns `422 EVIDENCE_REFERENCE_INVALID`; unknown or cross-tenant sources return the same `404 EVIDENCE_NOT_FOUND` response.

The response contains the canonical reference, asset digest, transcript processing provenance and bounded source time range. It never exposes a storage locator or raw audio. Audio excerpt retrieval is a separate capability and must independently re-authorize the resolved reference at access time.

## Producers

- Structured extraction responses add `evidence_reference` to each existing evidence span, preserving original span fields for compatibility.
- Lexical transcript search and hybrid retrieval hits include the same reference for the complete segment when it fits the public reference bound.
- Python `EvidenceSpan.to_reference` and `SearchCandidate.evidence_reference` implement the same schema identity and Unicode offset semantics.

Access audit events contain only bounded revision and actor metadata. They do not contain transcript text, quotes, segment IDs, storage references, audio bytes or credentials.

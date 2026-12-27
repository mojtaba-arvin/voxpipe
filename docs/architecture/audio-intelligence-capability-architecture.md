# Audio Intelligence Capability Architecture and Execution Plan

**Status:** Proposed target architecture and executable delivery baseline  
**Scope:** VoxPipe-owned, reusable audio intelligence capabilities and their public contracts  
**Audience:** Maintainers, API/SDK consumers, operators, evaluators and contributors  
**Privacy classification:** Public architecture. This document contains no consumer identities, private product identifiers, or consumer-specific implementation details.

## 1. Executive decision

VoxPipe shall evolve as an independent, self-hostable, provider-neutral audio intelligence engine. Its responsibility is to transform authorized audio assets into immutable, searchable, evidence-linked speech and knowledge artifacts through versioned contracts.

The canonical pipeline is:

`Audio asset → validated media → speech signals → transcript → aligned speakers and events → structured knowledge → evidence-backed retrieval`

The architecture is capability-oriented, not consumer-oriented. Capabilities are reusable and independently testable. A deployment may enable only the capabilities it has configured and authorized. Optional or quality-sensitive capabilities must never be implied by the presence of a related API route.

### 1.1 Product boundary

VoxPipe owns:

- Audio ingestion, validation, normalization metadata and media lifecycle within its declared retention boundary.
- Speech processing contracts and provider/model adapters.
- Language identification, speech activity, transcription, alignment and diarization.
- Generic acoustic, temporal and conversational measurements.
- Generic structured extraction, entity/relation/event representations and evidence validation.
- Transcript indexing, retrieval, provenance and source navigation.
- Durable workflows, provider routing, cost/latency budgets, retry safety and operational telemetry.
- Public APIs, SDKs, CLI, MCP interface, schemas, compatibility policy and self-hosted deployment.

VoxPipe does not own:

- End-user identity, authentication UX, account lifecycle, billing or product entitlements.
- Mobile device registration, native recording, call-recording permissions or recording-library UX.
- Product-specific business policy, domain decisions, final recommendations or regulated professional judgment.
- Downstream task execution or side effects in external systems.
- A consumer's database, tenant model or orchestration state.

Consumers integrate through public, versioned interfaces. They must not depend on VoxPipe internal tables, worker internals, provider SDKs or storage paths.

### 1.2 Architectural principles

1. **Contracts before adapters:** domain contracts remain provider-neutral; adapters translate external formats.
2. **Evidence before assertions:** every derived claim retains source provenance and, where applicable, exact supporting spans.
3. **Immutable source revisions:** derived artifacts bind to exact asset/transcript revisions and processing configurations.
4. **Tenant isolation by construction:** authorization scope is derived from verified identity; caller-supplied tenant identifiers never grant access.
5. **Local-first and opt-in egress:** local processing is a first-class path; hosted providers and paid spend remain disabled until explicitly configured.
6. **Durable asynchronous execution:** accepted work survives process restarts and is idempotent under retry.
7. **Quality claims require evidence:** API availability, fixture tests and read-speech benchmarks do not prove natural-conversation or domain accuracy.
8. **Modular monolith until measured otherwise:** introduce service boundaries only when benchmarked constraints justify them.
9. **Privacy by default:** audio, transcript text, private identifiers and model payloads are excluded from public artifacts and routine telemetry.
10. **Capability negotiation:** consumers can discover configured capabilities, contract versions and limitations without learning infrastructure details.

## 2. Capability map

The following capability groups define the target product surface. Their inclusion in this architecture is a target, not a claim that every capability is currently implemented or production-qualified.

| Domain | Capability group | Core outputs |
|---|---|---|
| A. Media | Ingestion and asset management | Asset identity, media metadata, validation report |
| B. Speech | Speech recognition | Immutable transcript revisions, segment/word timing |
| C. Speech | Language and speech activity | Language hypotheses, VAD regions, confidence |
| D. Speech | Alignment and diarization | Word/phoneme timing, speaker turns, overlap |
| E. Speech | Speech characteristics | Pace, pauses, fluency and prosodic measurements |
| F. Conversation | Conversation structure | Turns, interruptions, overlap, temporal patterns |
| G. Knowledge | Structured extraction | Entities, events, topics, relations, actions, decisions |
| H. Evidence | Provenance and evidence navigation | Claim-to-source links, time ranges, source excerpts |
| I. Retrieval | Search and discovery | Lexical, semantic and hybrid ranked results |
| J. Integration | API, SDK, CLI, MCP and events | Stable client interfaces and asynchronous notifications |
| K. Runtime | Workflow and provider execution | Durable state, retries, routing and bounded budgets |
| L. Governance | Security, privacy and quality | Tenant boundaries, retention, audit and evaluation evidence |

### 2.1 Current repository implementation status (2026-12-23)

The capability map above is the target product surface. This status matrix records what the repository already implements, what is partial, and what remains planned; it is not a production-readiness assertion.

| Status | Capability | Repository evidence and boundary |
|---|---|---|
| Implemented | Batch media ingestion, validation, tenant-scoped persistence, durable jobs and local erasure | [Ingestion architecture](ingestion.md), [storage architecture](storage.md), [PostgreSQL architecture](postgres.md), and the versioned ingestion API. |
| Implemented | Provider-neutral transcription, VAD, language identification, diarization and transcript provenance | [Speech intelligence contracts](speech-intelligence.md); model-quality and natural-conversation limitations remain explicit. |
| Implemented | PostgreSQL-native durable workflows, retries, leases, cancellation and provider routing | [Durable workflows](durable-workflows.md), [adaptive model routing](adaptive-model-routing.md), and the runtime operations documentation. |
| Implemented | Tenant-scoped structured extraction with evidence validation, durable workflow and Consumer API | [Structured intelligence](structured-intelligence.md), the OpenAPI contract and completed [Issue #594](https://github.com/mojtaba-arvin/voxpipe/issues/594) / [PR #596](https://github.com/mojtaba-arvin/voxpipe/pull/596). |
| Implemented | Lexical and pgvector-backed semantic hybrid transcript retrieval | [Hybrid retrieval](hybrid-retrieval.md). Semantic model provisioning remains opt-in; this does not imply a human-judged relevance score. |
| Implemented | First-party CLI/MCP surfaces and privacy-safe observability | [CLI architecture](cli.md), [MCP capabilities](mcp-capabilities.md), and [operational view](operational-view.md). |
| Complete | General-purpose evidence resolution and bounded audio source navigation | Revision-bound evidence resolution is delivered in [PR #632](https://github.com/mojtaba-arvin/voxpipe/pull/632); bounded tenant-authorized audio excerpts are delivered in [PR #623](https://github.com/mojtaba-arvin/voxpipe/pull/623). Main Validate, Runtime Integration, S3-compatible storage integration and guided quickstart passed on `de72a844e9fca39f3690edfed0fda1bb7d050686`. |
| Implemented | Word timing, alignment and speaker attribution as inputs to conversation structure | Overlap-aware queryable timeline and temporal annotations are delivered by [PR #642](https://github.com/mojtaba-arvin/voxpipe/pull/642) and [PR #648](https://github.com/mojtaba-arvin/voxpipe/pull/648); natural-conversation quality remains a separate evaluation. |
| Complete | Hybrid retrieval lifecycle and structured entity filtering | PRs [#651](https://github.com/mojtaba-arvin/voxpipe/pull/651), [#652](https://github.com/mojtaba-arvin/voxpipe/pull/652) and [#653](https://github.com/mojtaba-arvin/voxpipe/pull/653) deliver immutable index generations, atomic activation/rollback, tenant/metadata filtering, source provenance and deterministic retention. Post-merge Validate #51907782020 passed on protected main; human-judged qrels remain optional. |
| Complete | Typed Go client and SDK ergonomics | Go SDK generated from versioned OpenAPI with shared conformance, transport, auth, error, retry/idempotency, pagination and local consumer examples; completed in [PR #658](https://github.com/mojtaba-arvin/voxpipe/pull/658). |
| Complete | Multi-tenant capacity, fairness and overload qualification | [PR #666](https://github.com/mojtaba-arvin/voxpipe/pull/666) merged as 4b8619cbb9241d6f2ecc7a002cb8e172e89961d5; configurable per-tenant active-workflow cap, noisy-neighbor fairness benchmark, aggregate artifact read-back and post-merge Validate/Runtime/security/PITR checks passed. Production capacity remains a separate operator concern. |
| Implemented | Overlap-aware conversation timeline and source-linked pause/interruption/response-latency annotations | Contract and tenant-scoped API are merged in [PR #642](https://github.com/mojtaba-arvin/voxpipe/pull/642) and [PR #648](https://github.com/mojtaba-arvin/voxpipe/pull/648); synthetic tests do not establish natural-conversation accuracy. |
| Implemented | Measurable fluency/pronunciation feature availability with explicit uncertainty and abstention | Assessment API and aggregate-only technical evaluation are delivered by [PR #649](https://github.com/mojtaba-arvin/voxpipe/pull/649) and [PR #650](https://github.com/mojtaba-arvin/voxpipe/pull/650). Pronunciation/prosody remain unavailable without validated alignment/features; no universal proficiency score or natural-speech accuracy claim is made. |
| Complete | Signed tenant-scoped webhooks and durable retry/dead-letter delivery | [PR #659](https://github.com/mojtaba-arvin/voxpipe/pull/659) merged as `c7cb539c8f619fc79646d34d02d9642063dd3c9c`; exact-head Validate/Runtime Integration and post-merge main Validate/Runtime Integration passed. Issue [#617](https://github.com/mojtaba-arvin/voxpipe/issues/617) is closed. |
| Complete | Versioned real-time speech streaming with bounded buffers and reconnect semantics | Versioned schemas/session lifecycle in [PR #661](https://github.com/mojtaba-arvin/voxpipe/pull/661) and bounded ingress, durable restart replay and latency conformance in [PR #665](https://github.com/mojtaba-arvin/voxpipe/pull/665); exact-head and post-merge Validate/Runtime checks passed on 38a97ac40c288c41a09dbb2af89d0e9ff499dfc3. Issues #606, #618 and #619 are closed. |
| Deferred / non-gating | Human-judged retrieval relevance and representative natural-conversation evaluation corpora | These remain optional until suitable licensed/consented data and an explicit acceptance target exist; synthetic/read-speech fixtures do not substitute for them. |
| Deferred / non-gating | Hosted-provider activation, production deployment, live customer traffic, operator RPO/RTO and deployment-specific SLO acceptance | These require separately authorized credentials, spend, target environments and accountable operators; they are not repository software merge gates. |

## 3. Canonical domain model and data contracts

### 3.1 Core entities

The public domain model should converge on the following entities. Existing schemas may use different names; changes must be introduced through compatibility-reviewed migrations rather than parallel competing concepts.

- **AudioAsset:** immutable identity for an uploaded or imported audio object; includes content hash, byte size, media type, duration when known, channel/sample metadata, storage abstraction and retention state.
- **IngestionSession:** durable upload/processing request with idempotency key, lifecycle state, bounded errors and timestamps.
- **ProcessingRun:** immutable record of a task execution, including task type, source revision, configuration fingerprint, provider/model identity, software version and execution outcome.
- **Transcript:** logical transcript identity associated with one asset.
- **TranscriptRevision:** immutable text/segment revision; records language, normalization policy, revision number and producing ProcessingRun.
- **TranscriptSegment:** speaker-attributed or unattributed text span with start/end time, confidence and source linkage.
- **WordToken:** token-level text, start/end time, confidence and parent segment.
- **Speaker:** conversation-local anonymous speaker identity. It is not a real-world identity or biometric identity.
- **SpeakerTurn:** temporal interval attributed to a conversation-local Speaker, including confidence and overlap metadata.
- **SpeechAnnotation:** typed annotation such as language span, VAD region, pause, overlap or acoustic measurement.
- **Extraction:** durable request and result for one immutable transcript revision and one versioned extraction profile.
- **KnowledgeClaim:** typed extracted proposition with schema version, confidence, evidence references and provenance.
- **EvidenceSpan:** exact transcript/source range supporting or contradicting a claim; may reference asset time range and token/segment identifiers.
- **IndexGeneration:** immutable index build tied to source revision, embedding model/version and indexing configuration.
- **Workflow:** durable execution state, attempt history and terminal outcome; journal payloads must not contain raw audio, transcript text or provider secrets.

### 3.2 Contract invariants

- Every tenant-owned record is tenant-scoped and protected by database row-level security where supported.
- Every derived object references its source asset and exact source revision.
- Source timestamps are represented in a documented timebase (milliseconds or integer microseconds); conversion and rounding rules are explicit.
- Intervals are half-open `[start, end)`, non-negative and bounded by known media duration.
- Unknown values are represented as unknown, not fabricated defaults.
- Confidence values identify their scale and calibration status. A raw provider score must not be presented as a calibrated probability.
- Speaker identifiers are local to the source conversation unless a separately reviewed cross-session capability is introduced.
- Schema evolution is additive where possible. Breaking changes require a new contract major version and migration guidance.
- Idempotency keys are scoped to tenant and operation. Reuse with a different payload is a conflict.
- API responses never expose internal storage paths, provider credentials, raw stack traces or database identifiers that are not part of the public contract.

### 3.3 Provenance envelope

Every generated artifact should expose a compact provenance envelope:

- source asset ID and content digest;
- transcript ID and immutable revision, when applicable;
- processing run ID and task type;
- provider and model identifier, immutable model revision/digest where available;
- prompt, extraction profile or configuration version where applicable;
- VoxPipe software/API contract version;
- creation time and completion status;
- evidence references and validation status;
- limitations or abstention reasons.

Provenance must be sufficient to reproduce or explain the processing path without exposing secrets or private source content in logs.

## 4. Media ingestion and asset lifecycle

### 4.1 Required capabilities

1. Authenticated upload session creation with explicit byte limits and media allowlists.
2. Content hash and expected-size verification.
3. Idempotent session creation and safe retry after ambiguous network failures.
4. Streaming upload to VoxPipe-controlled storage without forwarding audio to model vendors.
5. Media probing and validation for codec, container, sample rate, channel count, duration and decodability.
6. Explicit handling of malformed, truncated, silent, empty and unsupported media.
7. Optional normalization/transcoding behind a reproducible adapter with original-source preservation.
8. Configurable local filesystem and S3-compatible storage adapters.
9. Tenant-scoped retention, erasure and legal-hold-aware lifecycle state.
10. Clear distinction between upload completion, processing acceptance, processing completion and erasure completion.

### 4.2 Upload and processing lifecycle

`created → uploading → uploaded → queued → processing → completed | failed | cancelled`

The state machine must define legal transitions, lease ownership, timeout behavior and recovery after worker restart. A client timeout must not cancel durable work. Cancellation is not erasure.

### 4.3 Resumability and scale

Chunked/resumable upload is a future capability, not an implied guarantee. Before implementing it, define chunk identity, checksum, ordering, expiration, concurrent upload semantics and final object verification. Storage adapters must expose capabilities rather than pretending all backends support identical semantics.

## 5. Speech processing capabilities

### 5.1 Speech recognition (ASR)

Required contract features:

- Provider-neutral transcription request and response.
- Language hint and language-detection policy.
- Segment and word-level timing when supported.
- Explicit task/model/provider provenance.
- Configurable decoding and normalization profiles.
- Partial/empty/low-confidence result handling.
- Provider timeout, cancellation, bounded retries and circuit breaking.
- Local CPU inference as a supported baseline; optional accelerator and hosted providers.
- No silent provider switch that violates data residency, spend or quality policy.

Provider adapters must declare supported languages, timestamps, streaming, diarization, batch limits, audio formats, data-egress behavior and cancellation semantics. Unsupported features must be explicit.

### 5.2 Language identification (LID)

- Whole-recording and segment-level language hypotheses.
- Confidence/abstention and supported-language inventory.
- Configurable minimum evidence and unknown-language behavior.
- Optional code-switch span detection.
- Distinction between language detection and script detection.
- Evaluation on disjoint validation/test partitions.
- No universal multilingual or noisy-field accuracy claims without representative evidence.

### 5.3 Voice activity detection (VAD)

- Speech/non-speech intervals with frame or region resolution.
- Configurable threshold and padding policy.
- Explicit distinction between frame-labelled ground truth and utterance-envelope proxy labels.
- Missed-speech, false-positive, boundary and latency metrics.
- VAD output must not delete or overwrite original audio.

### 5.4 Alignment

- Segment and word alignment against immutable transcript text.
- Optional phoneme-level alignment where the language/model supports it.
- Alignment confidence and invalid/unmatched token states.
- Monotonicity and duration validation.
- Explicit behavior for punctuation, normalization, contractions and non-speech tokens.
- Alignment failure must not rewrite the transcript silently.

### 5.5 Diarization and speaker turns

- Conversation-local anonymous speaker IDs.
- Speaker-turn intervals and per-turn confidence.
- Overlap and simultaneous-speech representation.
- Unknown/unassigned speaker state.
- Optional channel-aware hints where channel semantics are trustworthy.
- Stable mapping within one processing run and explicit remapping semantics across reruns.
- Evaluation using DER/JER and overlap-aware measures on suitable held-out data.
- No voice identity, cross-recording identity or biometric identification by implication.

### 5.6 Speech characteristics and assessment evidence

Provide measurable features rather than opaque universal scores:

- speaking rate and articulation-rate definitions;
- pause count, duration and distribution;
- silence ratio with VAD policy provenance;
- filled-pause and disfluency annotations where supported;
- word/phoneme alignment evidence;
- pitch/prosody measurements with sampling and normalization metadata;
- intelligibility-related observations only where a validated method exists;
- per-feature confidence, availability and limitations.

A generic assessment API may aggregate these measurements, but normative scoring, proficiency level, educational judgment or professional interpretation belongs to a separately versioned assessment profile and must be independently validated. Avoid demographic or accent-based judgments.

### 5.7 Transcript normalization, correction and revision lineage

Transcript text must preserve both source fidelity and consumer usability:

- Keep the raw provider hypothesis immutable and distinguish it from normalized, display and search representations.
- Apply versioned language-aware normalization profiles for punctuation, casing, numerals, whitespace, orthographic variants and script handling.
- Preserve token-to-source mappings so normalization never breaks word timing or evidence references.
- Treat transliteration, translation and text correction as separate derived artifacts; none may silently replace the source transcript.
- A human or automated correction creates a new immutable TranscriptRevision with actor/method provenance, diff metadata and an explicit parent revision.
- Recompute or invalidate downstream alignment, extraction and index artifacts when their source revision changes.
- Expose revision comparison and identify which derived artifacts are stale versus current.
- Never normalize away uncertainty, disfluencies or meaningful spoken forms without an explicit profile.

### 5.8 Audio quality and preprocessing

Provide optional, reproducible preprocessing and diagnostics while preserving the original asset:

- Detect unsupported codecs, clipping, long silence, channel imbalance, sample-rate anomalies and corrupted/truncated media.
- Report measurable quality indicators with method, units and limitations; do not convert them into unsupported intelligibility claims.
- Offer resampling, channel selection/mixing, loudness normalization and noise reduction only through explicit, versioned transforms.
- Store derived media as separate artifacts linked to the source digest and transform configuration.
- Preserve source time mapping across transforms; if a transform changes duration or alignment, expose the mapping or mark source navigation unavailable.
- Keep enhancement opt-in and compare output quality against the original; never overwrite the original audio.
- Bound CPU/GPU, memory, temporary storage and processing time for every transform.

### 5.9 Translation and export adapters

Translation and presentation formats are useful integrations but must remain derived outputs:

- Optional translation adapters declare source/target language coverage, provider, model revision, data-egress behavior and cost.
- Translation output retains sentence/segment alignment to the source transcript where available and is never represented as verbatim speech.
- Export adapters may provide JSON, SRT and WebVTT with explicit timebase, speaker-label and escaping rules.
- Exports must preserve provenance and revision identity; lossy formats must not become the canonical source of truth.
- Translation and export are independently configurable and are not required for core transcription or extraction.

## 6. Conversation intelligence

### 6.1 Conversation structure

Build a reusable conversation timeline from transcript segments and speaker turns:

- turn boundaries and duration;
- turn-taking sequence;
- interruptions and overlapping speech;
- response latency and silence intervals;
- question/answer adjacency candidates;
- topic boundary candidates;
- speaker participation statistics with clearly defined denominators.

These are descriptive signals, not intent or sentiment conclusions.

### 6.2 Intent and conversational signals

Generic, configurable extraction may identify:

- questions, requests and responses;
- expressed intent and conversational act;
- complaint/praise/concern candidates;
- commitments, offers and refusals;
- unresolved questions;
- conversational topic changes.

Each label set must be versioned and have documented definitions, exclusions, language coverage and evaluation data. Do not hard-code one business taxonomy into the engine.

### 6.3 Emotion and sentiment boundary

Emotion, sentiment, personality, trustworthiness and mental-state inference are not baseline capabilities. Any future affect-related feature requires a separate policy, scientific review, clear non-diagnostic framing, explicit opt-in, language/culture evaluation and evidence that the feature is appropriate for the intended context. Do not infer sensitive traits or present affect estimates as facts.

## 7. Structured knowledge extraction

### 7.1 Generic extraction primitives

The extraction engine should support schema-driven extraction of:

- entities and typed attributes;
- relations between entities;
- events and event participants;
- topics and subtopics;
- actions and action owners when explicitly stated;
- decisions and decision rationale when present in source;
- commitments, deadlines and quantities;
- questions, answers and unresolved items;
- risks, issues and constraints;
- definitions, procedures and factual statements.

These are generic primitives. Domain-specific schemas, validation rules, risk thresholds and decisions remain outside the core engine.

### 7.2 Extraction profiles

An ExtractionProfile is a versioned declarative configuration containing:

- output schema and schema version;
- allowed claim types and required fields;
- language and normalization policy;
- provider/model constraints and data-egress policy;
- prompt/template version and digest;
- confidence/abstention policy;
- evidence requirements;
- maximum output size, latency and cost budgets;
- optional human-review requirements.

A profile must be immutable once used by an extraction run. New behavior creates a new profile version.

### 7.3 Evidence validation

Every claim must include one or more evidence references, or an explicit `insufficient_evidence`/abstention result. Validation must check:

- referenced transcript revision matches the extraction source;
- segment/token IDs exist within that revision;
- quoted text is an exact or explicitly normalized source span;
- timestamps correspond to the referenced source interval;
- claim fields satisfy the selected schema;
- unsupported fields are rejected or marked unknown;
- contradictory evidence can be represented rather than silently discarded.

Evidence matching proves traceability, not semantic truth. Confidence is not correctness. High-impact workflows may require independent review.

### 7.4 Extraction workflow

`requested → queued → running → completed | failed | cancelled`

The workflow must be durable, tenant-scoped, idempotent per source revision/profile/configuration and recoverable after lease loss. Persisted results are reused after retry; provider calls are not repeated when a valid result already exists. Workflow journals contain identifiers and state metadata only, never raw transcript text, provider responses or credentials.

The current extraction implementation is tracked separately and must be treated as an enabling dependency for the broader capability roadmap, not duplicated by a parallel extraction service.

## 8. Evidence, provenance and source navigation

### 8.1 Evidence API

A first-class Evidence API should allow a client to resolve a claim or search result to:

- source asset and immutable transcript revision;
- segment, word and optional phoneme range;
- start/end time and channel when available;
- speaker turn and conversation-local speaker;
- exact source text or authorized excerpt;
- provenance and evidence-validation status.

The API must enforce the same tenant scope and retention/erasure rules as the source asset. If source audio has been erased or access is restricted, return a truthful unavailable state rather than a stale playable link.

### 8.2 Audio navigation

Provide a safe source-navigation operation that resolves an authorized time range to a bounded audio excerpt or stream. It must not expose permanent public object URLs. Enforce maximum clip duration, tenant authorization, range validation, retention status and audit requirements.

Implemented by `POST /v1/evidence/excerpt`: the server resolves only immutable tenant-authorized evidence references, reads from the canonical local/S3 source, enforces per-tenant budgets and media bounds, and streams private non-cacheable bytes without exposing object URLs or storage locators. Shared erasure guards serialize excerpt reads with retention and hard-erasure operations.

### 8.3 Contradictions and uncertainty

Evidence models must permit multiple supporting and contradicting spans, low-confidence claims, missing context and abstention. Do not force every extraction into one definitive answer.

## 9. Search, retrieval and knowledge access

### 9.1 Search modes

- Lexical full-text search for exact terms and predictable local operation.
- Semantic vector retrieval using explicitly provisioned embedding models.
- Hybrid retrieval with configurable rank fusion.
- Filtered retrieval by time range, language, speaker, asset and allowed metadata.
- Evidence-aware result expansion to adjacent transcript context.
- Optional query expansion and reranking behind replaceable adapters.

### 9.2 Index lifecycle

Each IndexGeneration is tied to an immutable transcript revision, embedding model/version, chunking policy, normalization version and indexing code version. Re-indexing creates a new generation; it does not mutate historical provenance.

### 9.3 Retrieval quality and security

- Tenant and authorization filters apply before candidate exposure, not only after ranking.
- Retrieval results include source spans and provenance.
- Query and result logs are content-minimized.
- Embedding model changes trigger controlled comparisons and reindexing plans.
- Measure Recall@K, MRR/nDCG and human-judged relevance on suitable evaluation sets.
- No production semantic-search quality claim based solely on successful vector queries or synthetic fixtures.
- Hybrid retrieval must degrade safely to lexical mode when vector capability is not configured.

## 10. API, SDK, CLI, MCP and event interfaces

### 10.1 Consumer API

The authenticated HTTP API is the canonical integration boundary. Organize operations around capabilities:

- capability discovery and health/readiness;
- ingestion sessions and asset metadata;
- processing status and cancellation;
- transcript and revision retrieval;
- speech annotations and alignment;
- extraction request/status/result;
- evidence resolution and audio navigation;
- lexical/semantic/hybrid search;
- erasure request/status;
- operational aggregates under separate least-privilege scopes.

Every operation requires documented scope, tenant behavior, idempotency, pagination, rate limits, error codes and compatibility rules.

### 10.2 Capability discovery

Expose a tenant-safe capability document describing:

- API contract version;
- enabled task capabilities;
- supported media/languages at a coarse declared level;
- configured provider class without secrets;
- whether a feature is unavailable, disabled, degraded or ready;
- known limitations and required scopes.

Do not expose infrastructure hostnames, secret names, internal queues or other tenants' configuration.

### 10.3 SDKs and generated clients

SDK language selection is evidence-based, not a parity checklist. The initial supported generated client is **Go**: the public GHif consumer has a maintained Go integration for ingestion creation/status/result retrieval and erasure, with request/response tests. The evidence is in mojtaba-arvin/ghif/internal/processing/voxpipe.go, voxpipe_result.go, voxpipe_erasure.go and their tests.

The existing Python CLI is a first-party operator surface, not evidence of demand for a separately maintained Python SDK. No public TypeScript/JavaScript consumer integration was found. Python SDK and TypeScript SDK generation are therefore deferred until independent public consumer evidence justifies their maintenance cost. Do not add speculative SDKs.

The Go SDK is generated from the versioned Consumer API and webhook OpenAPI documents using pinned oapi-codegen v2.8.0. Generated files live under sdk/go/generated/ and must never be edited manually. Handwritten code is limited to the public client facade, authentication/token sourcing, timeouts, retry/idempotency policy, typed error mapping, pagination helpers and examples. Regeneration is reproducible with make sdk-go-generate; CI runs the read-only drift check make sdk-go-check-generated.

SDK requirements:

- OpenAPI-derived request/response types and generated HTTP clients;
- authentication injection; tenant identity is derived from the verified bearer token and is never caller-supplied;
- bounded timeout and retry defaults that follow server status/Retry-After semantics;
- retries for safe reads and explicitly idempotent writes only; no blind retries of side-effecting POSTs;
- typed API errors, cancellation and stable pagination semantics;
- no hidden provider/model selection and no raw payload/secret logging;
- a language-neutral request/response conformance manifest consumed by every supported SDK;
- local/test end-to-end examples for ingestion, transcript, extraction, evidence and search.

The Go package is source-distributed in this repository at github.com/mojtaba-arvin/voxpipe/sdk/go; this decision does not publish an independent package or change ADR-0048 distribution channels.

### 10.4 CLI and MCP

CLI and MCP remain thin clients of the same authenticated Consumer API. They must not implement independent queues, bypass tenant authorization or expose internal storage. Provide safe machine-readable output, explicit wait timeouts, redaction and clear capability-not-configured errors.

### 10.5 Events and notifications

Add webhook/event delivery only after defining:

- event schema and version;
- per-tenant endpoint authorization and SSRF controls;
- request signing, timestamp and replay protection;
- delivery attempts, exponential backoff and dead-letter state;
- event IDs and consumer deduplication;
- secret rotation and endpoint verification;
- event ordering guarantees (or explicit lack thereof);
- payload minimization and no raw transcript/audio by default.

Events are at-least-once notifications, not exactly-once external side effects. Polling remains a supported fallback.

### 10.6 Real-time streaming

Real-time streaming is a later capability, not a hidden extension of batch ingestion. It requires separate contracts for session creation, chunk sequence, backpressure, partial hypotheses, finalization, reconnect/resume, latency budgets, cancellation, cost limits and retention. Start only after batch contracts and observability are stable.

## 11. Runtime, orchestration and provider governance

### 11.1 Durable workflow engine

- PostgreSQL-backed durable state and leases.
- Idempotent handlers and explicit retry classes.
- Bounded attempts, exponential backoff and jitter.
- Heartbeats, lease expiry and safe recovery.
- Cancellation and compensation semantics.
- Dead-letter visibility and operator replay controls.
- No transcript/audio content in workflow journals.
- Queue fairness and per-tenant concurrency limits.

### 11.2 Provider routing

Routing policy may consider task capability, language, model limits, privacy/data residency, cost, latency, provider health and measured quality. It must produce an auditable decision record.

Separate policy selection, availability fallback, quality escalation and transient retry. Share one retry budget to prevent amplification. A fallback is permitted only when it satisfies the same data-egress and quality policy.

### 11.3 Resource and cost controls

- Per-tenant quotas and concurrency budgets.
- Maximum audio duration/size and extraction output limits.
- CPU/GPU resource classes and queue admission control.
- Provider spend ceilings and explicit hosted-provider enablement.
- Cache keys bound to source digest, task, model and configuration.
- Deduplication of equivalent work without cross-tenant leakage.
- Backpressure and load shedding with documented retry behavior.

## 12. Security, privacy and governance

### 12.1 Security baseline

- Verified bearer principal; tenant derived server-side.
- Least-privilege scopes per operation.
- Forced row-level security and cross-tenant negative tests.
- Encryption in transit and at rest according to deployment configuration.
- Secrets available only to the process that needs them.
- SSRF-safe provider endpoints and webhook targets.
- Redirect restrictions and bounded network timeouts.
- Safe parsing of untrusted media and model output.
- Dependency, container and software-supply-chain scanning.
- Audit trails for access, deletion, configuration and operator actions.

### 12.2 Privacy and retention

Audio and transcripts are sensitive by default. Document retention by artifact class, deletion propagation, provider retention, backups, legal holds and recovery behavior. Distinguish local deletion from provider deletion and backup expiry. Never claim end-to-end erasure without evidence from every applicable storage and provider boundary.

### 12.3 Untrusted content

Audio, transcripts, extracted claims and retrieved documents are untrusted data. Instructions spoken in audio or embedded in transcripts must never be executed as system instructions. Extraction prompts and downstream agents must preserve this boundary.

### 12.4 Public artifacts

CI artifacts and public releases may contain aggregate metrics, schemas, checksums and sanitized diagnostics only. Never publish raw audio, transcript text, hypotheses, private sample identifiers, credentials or customer-derived embeddings.

## 13. Quality, evaluation and acceptance framework

### 13.1 Evaluation layers

Every capability is evaluated at four distinct layers:

1. **Contract correctness:** schema, API parity, authorization and compatibility.
2. **Runtime correctness:** retries, recovery, isolation, resource bounds and deterministic fixtures.
3. **Task quality:** task-specific metrics on appropriate held-out data.
4. **Operational fitness:** latency, throughput, memory, cost, availability and recovery objectives.

Passing one layer does not imply passing the others.

### 13.2 Required task metrics

| Capability | Candidate metrics |
|---|---|
| ASR | WER, CER, normalized/raw scores, language-stratified error |
| LID | accuracy, macro-F1, calibration, abstention coverage |
| VAD | precision/recall, boundary error, miss/false alarm |
| Alignment | aligned-token coverage, boundary error, monotonicity |
| Diarization | DER, JER, overlap-aware error, speaker-count error |
| Pronunciation evidence | phoneme/word alignment coverage and independently judged validity |
| Conversation | turn-boundary F1, overlap detection, interruption precision/recall |
| Extraction | schema validity, evidence precision/recall, claim-level correctness |
| Retrieval | Recall@K, MRR, nDCG, human-judged relevance |
| Runtime | p50/p95 latency, RTF, throughput, CPU/RAM, cost per audio minute |

Dataset manifests must record license/consent basis, revision, checksums, splits and evaluation protocol. Train/validation/test leakage is prohibited. Synthetic fixtures validate software behavior but do not establish task quality.

### 13.3 Claim policy

Every public quality claim must identify model/version, dataset/revision, split, sample count, metric definition, hardware and limitations. Read-speech results must not be generalized to natural conversation. Proxy labels must not be described as frame-level ground truth. No domain-specific accuracy claim without suitable independent evaluation.

## 14. Operational readiness and SLOs

Before production qualification, each deployment must define and measure:

- API availability and error-rate objectives;
- ingestion acceptance and completion latency;
- queue age and worker saturation;
- processing latency and real-time factor by task;
- provider error and fallback rates;
- storage growth, retention and deletion lag;
- tenant fairness and quota enforcement;
- backup/restore, off-host recovery and key custody;
- representative-volume RPO/RTO;
- alerting, incident response and rollback procedures.

Repository CI and disposable environments are not production evidence. Operator-controlled evidence must be separately recorded with date, environment class, method and scope.

## 15. Delivery strategy and milestone definitions

Milestones are capability outcomes, not arbitrary collections of tickets. Each milestone must have an explicit exit gate, dependencies, non-goals and evidence artifacts. Existing work items (including the active structured-extraction API implementation) must be linked or reused; do not create duplicate issues for work already underway.

### M0 — Architecture and contract baseline

**Outcome:** one coherent, versioned capability architecture and gap inventory.

Deliverables:
- reconcile this document with current README, roadmap, OpenAPI and ADRs;
- map implemented, partial, missing and deferred capabilities;
- establish capability discovery and contract compatibility rules;
- define canonical provenance and evidence envelope;
- identify security/privacy threats and data lifecycle boundaries.

Exit:
- architecture review completed;
- no conflicting ownership or duplicate domain contracts;
- work inventory links existing implementation and tests;
- every proposed capability has a measurable acceptance statement.

### M1 — Complete structured extraction as a product capability

**Outcome:** a consumer can request, observe and retrieve evidence-grounded generic knowledge from an immutable transcript revision.

Deliverables:
- complete the existing extraction API/workflow work item;
- typed, versioned schemas for entities, events, topics, relations and action items;
- extraction profiles and immutable configuration fingerprints;
- evidence validation and provenance;
- CLI and contract documentation;
- tenant isolation, retry/recovery, idempotency and local-provider tests;
- truthful disabled/unconfigured behavior.

Exit:
- exact-head API, Python/PostgreSQL, Go/PostgreSQL, OpenAPI and runtime tests pass;
- repeated request does not duplicate provider execution;
- cross-tenant reads/writes are denied;
- every returned claim is source-linked or explicitly abstained;
- no hosted provider or paid spend occurs unless explicitly configured.

### M2 — Evidence API and audio source navigation

**Outcome:** clients can resolve any transcript/extraction/search result to authorized source evidence.

Deliverables:
- evidence resolution contract;
- segment/word/time-range navigation;
- bounded audio excerpt access;
- provenance envelope and evidence status;
- retention/erasure-aware unavailable states;
- authorization, audit and tenant-isolation tests.

Implementation note: the initial reference resolver and shared producer schema are documented in [evidence resolution](evidence-resolution.md); the bounded audio excerpt endpoint remains the next M2 child (#623).

Exit:
- every supported evidence reference resolves to the exact immutable revision;
- invalid, expired, erased and cross-tenant references fail safely;
- no permanent public object URL is exposed.

### M3 — Speech timeline and conversation structure

**Status: Complete for the defined software scope.** The overlap-aware timeline contract and queryable temporal-annotation API are merged in [PR #642](https://github.com/mojtaba-arvin/voxpipe/pull/642) and [PR #648](https://github.com/mojtaba-arvin/voxpipe/pull/648). The [ingestion path](https://github.com/mojtaba-arvin/voxpipe/blob/main/src/voxpipe/ingestion/service.py) retains channel count, track index and channel layout only when source probing provides them; no speaker-to-channel attribution is inferred. The [synthetic overlap fixture protocol](https://github.com/mojtaba-arvin/voxpipe/blob/main/docs/research/evaluation-synthetic-overlap.md) and [aggregate report](https://github.com/mojtaba-arvin/voxpipe/blob/main/eval/issue47/aggregate_speech.py) provide pipeline evidence, not timeline-annotation accuracy or natural-conversation quality evidence.

**Outcome:** consistent, queryable temporal structure across words, segments, speakers and conversational events.

Deliverables:
- reconcile transcript/word/speaker/time contracts;
- overlap-aware turn representation;
- interruption, pause and response-latency annotations;
- channel metadata where reliable;
- timeline query and result pagination;
- evaluation protocol and aggregate-only artifacts.

Exit:
- interval invariants and overlap cases are tested;
- reruns preserve source immutability and provenance;
- quality metrics are reported only on suitable labelled evaluation data.

### M4 — Pronunciation and speech assessment evidence

**Status: Complete.** The tenant-scoped assessment API and aggregate-only technical evaluation are merged in [PR #649](https://github.com/mojtaba-arvin/voxpipe/pull/649) and [PR #650](https://github.com/mojtaba-arvin/voxpipe/pull/650). Unsupported pronunciation/prosody features abstain explicitly; no natural-speech accuracy or universal proficiency score is claimed.

**Outcome:** expose measurable speech characteristics and alignment evidence without making unsupported normative judgments.

Deliverables:
- word/phoneme alignment capability inventory;
- pause, pace, fluency and prosody feature contracts;
- language capability declarations and abstention;
- versioned assessment profiles;
- independent evaluation plan and limitations;
- client examples.

Exit:
- each feature has an explicit definition, unit, source and confidence semantics;
- unsupported languages/features return explicit unavailable states;
- no universal score or proficiency claim is made without validated evidence.

### M5 — Retrieval and knowledge quality

**Outcome:** evidence-aware lexical, semantic and hybrid search with reproducible index lifecycle.

Deliverables:
- immutable IndexGeneration contract;
- embedding provider/model registry and explicit provisioning;
- filter-before-ranking tenant security;
- evidence expansion and source navigation;
- a reproducible technical retrieval evaluation harness and index migration/rebuild/deletion tests;
- optional human-judged relevance evaluation only if approved data and independent assessors are available; this is not a software-completion gate.

Exit:
- tenant isolation tests pass before candidate exposure;
- index generation is bound to source/model/config versions;
- benchmark reports Recall@K/MRR/nDCG where suitable labels exist, with silver and human-judged evidence clearly distinguished;
- lexical fallback works when semantic retrieval is unavailable;
- lack of human assessors does not block repository-owned retrieval implementation or software completion.

### M6 — SDKs and integration ergonomics

**Outcome:** typed, reliable clients for selected languages with conformance coverage.

**Status:** Complete — [PR #658](https://github.com/mojtaba-arvin/voxpipe/pull/658); Go selected from public GHif integration evidence, OpenAPI generation pinned and reproducible, shared request/response conformance and local consumer workflow validated in CI. See [ADR-0052](../decisions/ADR-0052-sdk-strategy.md) for the repository-tied SemVer and compatibility policy.

Deliverables:
- prioritize client languages from demonstrated demand;
- generate or contract-test typed SDKs from OpenAPI;
- shared retry, idempotency, pagination and wait helpers;
- examples for ingestion → transcript → extraction → evidence → search;
- Repository-tied OpenAPI SemVer and SDK source-compatibility policy (ADR-0052; no independent SDK release train).

Exit:
- each SDK passes the same conformance suite;
- no SDK duplicates provider routing or tenant logic;
- clean local integration works without paid provider credentials.

### M7 — Event notifications and asynchronous integration

**Outcome:** secure, replay-safe completion notifications with polling fallback.

Deliverables:
- versioned event envelope and subscription lifecycle;
- signed delivery, replay protection and endpoint validation;
- retry/dead-letter and delivery observability;
- consumer deduplication guidance;
- privacy-minimized payloads.

Exit:
- duplicate and out-of-order delivery tests pass;
- SSRF and signature verification tests pass;
- polling remains correct when notifications fail;
- no exactly-once external side-effect guarantee is claimed.

### M8 — Real-time streaming foundation

**Outcome:** a separately versioned streaming contract with bounded latency and resource behavior.

Deliverables:
- streaming session and chunk protocol;
- sequence, replay and reconnect semantics;
- partial/final hypothesis contracts;
- backpressure, cancellation and admission control;
- latency/quality/cost benchmark;
- operational runbook.

Exit:
- load, reconnect, loss, duplication and cancellation tests pass;
- latency SLO is measured on declared hardware;
- batch API behavior remains unchanged;
- streaming is enabled only where deployment capacity is qualified.

### M9 — Production qualification and scale

**Outcome:** a measured, secure and recoverable deployment profile.

Deliverables:
- repository-owned representative concurrency/capacity benchmarks, per-tenant fairness and overload tests;
- deployment and operator evidence requirements documented separately from repository CI;
- production backup/restore, off-host recovery, key custody and RPO/RTO evidence only when a real deployment is explicitly in scope and an authorized operator target exists;
- alerting, incident and rollback runbooks and a deployment-specific SLO report where applicable.

Exit:
- repository-owned capacity limits and failure modes are documented and reproducibly tested;
- any explicitly required target-deployment operator evidence is separately recorded with its owner and lifecycle boundary;
- optional production/operator evidence does not block software completion;
- no repository CI result is substituted for production evidence.

## 16. Work-item creation and dependency rules

The milestone plan should be converted into atomic issues only after inventory reconciliation.

Rules:

1. Search open and recently closed issues for an equivalent scope before creating a new issue.
2. Reuse the active structured-extraction implementation issue and its pull request; do not duplicate it.
3. Create one parent/epic issue per milestone, then implementation issues grouped by independently verifiable deliverables.
4. Every issue must include problem statement, scope, explicit non-goals, dependencies, acceptance criteria, test/evidence requirements and documentation impact.
5. Keep operator-owned evidence tasks distinct from repository implementation tasks.
6. Do not make optional quality research or unavailable private datasets release blockers.
7. Use dependency links and milestone assignment; avoid giant issues that mix API, model research, UI and production operations.
8. Add labels from a controlled taxonomy: `area:*`, `type:*`, `priority:*`, `status:*`, and `evidence:*`. Preserve existing repository conventions and machine-managed labels.
9. Milestone names and issue titles must be public-safe and contain no consumer names, product identifiers or private requirement references.
10. Issue creation must be idempotent at the planning level: a second run finds and updates/reports existing matching issues rather than creating duplicates.

## 17. Recommended public label taxonomy

Create only labels that do not already exist. Preserve existing labels and their colors/descriptions unless a deliberate migration is approved.

| Label | Meaning |
|---|---|
| `area:contract` | HTTP/OpenAPI and consumer contract (existing repository label) |
| `area:speech` | ASR, VAD, LID, alignment and diarization |
| `area:conversation` | Conversation structure and speech characteristics |
| `area:knowledge` | Extraction, schemas and claims |
| `area:evidence` | Provenance and source navigation |
| `area:retrieval` | Indexing and search |
| `area:integrations` | SDK, CLI, MCP and events |
| `area:runtime` | Workflow, providers and performance |
| `security` | Privacy, authorization and supply chain (existing repository label) |
| `area:quality` | Evaluation and benchmarks |
| `type:architecture` | Architecture/contract decision |
| `type:feature` | New capability |
| `type:hardening` | Reliability/security/performance |
| `documentation` | Documentation and examples (existing repository label) |
| `priority:P0` | Required foundation or blocking capability |
| `priority:P1` | High-value next capability (existing repository label) |
| `priority:P2` | Later capability |
| `evidence:contract` | Contract/conformance evidence required |
| `evidence:runtime` | Runtime/integration evidence required |
| `evidence:quality` | Independent task-quality evidence required |
| `evidence:operator` | Deployment/operator evidence required |

Status labels should follow existing automation conventions; do not create a second competing status system if the repository already has one.

## 18. Definition of done

A capability is done only when all applicable items are true:

- contract and schema are documented and versioned;
- implementation is behind a provider-neutral interface;
- authorization and tenant isolation are tested;
- idempotency, retries and recovery behavior are tested;
- errors and disabled/unconfigured states are truthful;
- observability is useful and content-safe;
- unit, integration and exact-head CI evidence passes;
- quality claims have suitable evaluation evidence or are explicitly withheld;
- deployment, privacy, retention and rollback implications are documented;
- CLI/SDK/MCP surfaces are updated where applicable;
- roadmap, work ledger and release notes are reconciled.

## 19. Explicit non-goals and deferred decisions

- No forced Rust rewrite or microservice decomposition without measured evidence.
- No mandatory hosted inference, API key or paid provider in ordinary CI.
- No biometric speaker identification or cross-recording identity by default.
- No product-specific workflows, domain policies or downstream side effects in the engine.
- No emotion/personality/mental-state inference as a baseline capability.
- No real-time streaming before batch contracts and runtime are stable.
- No claim of natural-conversation, clinical, educational or industrial accuracy without appropriate independent evaluation.
- No production-readiness claim from repository CI, synthetic fixtures or disposable infrastructure alone.
- No publication of private audio, transcripts, hypotheses, identifiers or customer-derived data.

## 20. Architecture governance

This document is the capability architecture and execution baseline. The following artifacts remain authoritative for their narrower concerns:

- OpenAPI and JSON Schemas: wire-level request/response truth.
- ADRs: accepted decisions and rationale for consequential design choices.
- Work ledger: machine-readable implementation state.
- Roadmap: current milestone progress and evidence.
- Operational runbooks: deployment-specific procedures and guarantees.

When these artifacts conflict, do not silently choose one. Open a reconciliation task, identify the owning contract, update the authoritative source and add regression checks where practical.

Changes to this architecture require a reviewed pull request. A change must state which capability, contract, ownership boundary, quality claim or milestone it affects, and how backward compatibility and privacy are preserved.

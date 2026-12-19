# VoxPipe Roadmap

This roadmap is an executable sequence of phase gates, not a promise of dates. Scope may be reordered when evidence justifies it; changes must be recorded.

## Phase 0 — Autonomous Engineering Foundation

**Goal:** Make repository work resumable, verifiable, and safe for independent agents.

- [x] Establish repository identity and agent operating rules.
- [x] Create a machine-readable work ledger.
- [x] Add dependency/cycle/state validation for the ledger.
- [x] Add CI to run repository validation on every pull request.
- [x] Define contribution and pull-request templates.
- [x] Define versioning, compatibility, and release policy.
- [x] Define threat model, data classification, and audio retention defaults (design-stage requirements documented; implementation gates remain for each feature).
- [x] Compare orchestration approaches for durable agent/task execution (selection deferred to a measured proof of concept).
- [x] Create a reproducible local development environment and validator test suite.
- [x] Add repository-scoped skills, specialist read-only agents, and an auditable agent execution protocol.

**Exit gate:** A clean checkout can validate itself; a new agent can identify the next unblocked task, execute it, and leave auditable progress without relying on chat history.

## Phase 1 — Audio Ingestion Foundation

- [x] Define canonical audio asset and session contracts.
- [x] Evaluate media probing and normalization tools before selecting an implementation (ffprobe isolated subprocess is the PoC primary; no binary is approved for distribution yet).
- [x] Implement batch ingestion orchestration with durable session metadata and lease-based resumable recovery; upload API remains separate.
- [x] Validate media type, duration, size, sample rate, and channel layout from actual file bytes (not client hints).
- [x] Add a separate full-file decode integrity gate; metadata probing alone does not prove that all audio packets decode.
- [x] Add object-storage abstraction and local filesystem development implementation.
- [x] Add lease-based stale-session recovery and failed/expired-session orphan reconciliation.
- [x] Add PostgreSQL metadata repository, versioned migrations, and forced tenant RLS.
- [x] Complete authenticated batch upload API and PostgreSQL-backed durable job queue (VP-0015 accepted; Python and Go/PostgreSQL CI passed on the implementation head).
- [x] Implement queue cancellation, bounded retries, dead-letter handling, and tenant-scoped job status.
- [x] Expose authenticated ingestion and asset-metadata capabilities through MCP (VP-0016 accepted; current search is metadata-only). Tenant-scoped lexical transcript search is delivered in Phase 4; hybrid/vector semantic search remains planned.
- [x] Reconcile staged-source expiry and enforce retention/deletion/audit propagation (VP-0018; upload leases, tenant audit events, terminal staging cleanup, configurable asset expiry; CI run 44469883406).
- [x] Add production identity, per-tenant quotas, rate limits, and upload deadlines (VP-0019).
- [x] Harden worker supervision, lease-loss handling, and queue observability (VP-0020).

**Exit gate:** An audio asset can be ingested, validated, stored, processed asynchronously, and traced end-to-end with deterministic tests.

## Phase 2 — Speech Intelligence

- [x] Define transcript, segment, speaker, timing, confidence, and provenance contracts (VP-0021; schema, provider-neutral port, validator, and offline contract tests completed).
- [x] Establish the provider-neutral STT port and local Faster-Whisper adapter (VP-0021/0022; pinned 100-item FLEURS Persian run: normalized WER 52.24%, CER 16.43%, RTF 0.1652; reproducible but below production quality).
- [x] Connect speech transcription to durable workflows (PR #73; local and hosted adapters use the same handler, immutable transcript persistence, verified audio integrity, stable workflow idempotency keys and lease heartbeats).
- [x] Add a vendor-specific hosted STT adapter behind explicit opt-in (PR #99 / ADR-0035: Deepgram Nova-3 multilingual, canonical transcript mapping, bounded HTTPS request/response, fake-transport tests, redacted error mapping, and conservative non-retryable ambiguous timeout). No API key or live call is claimed.
- Hosted-provider live activation and measured quality/latency/cost are explicitly non-gating: Deepgram remains `need_key`, remote egress is opt-in, and paid-test budget is USD 0.
- Shared breaker foundations, provider retry safety and CI-verified telemetry/alert evaluation are implemented. Live deployment wiring, vendor idempotency/reconciliation, dashboards and staging SLOs remain deployment-specific follow-ups, not repository milestone gates.
- [x] Implement provider-neutral VAD contracts, validated Silero/WebRTC adapters, deterministic evaluator and reproducible public-proxy comparison (VP-0023; FLEURS envelope labels are explicitly not frame-level ground truth; frame-labelled Persian quality work is non-gating).
- [x] Implement provider-neutral diarization contracts, validated ECAPA baseline, overlap capability declaration and deterministic DER/JER evaluation on a controlled held-out public split (VP-0024; natural consented overlap evaluation remains a non-gating quality follow-up).
- [x] Implement inventory-aware language identification with calibrated abstention (VP-0025; disjoint FLEURS validation/test evaluation and regression tests are in CI. Code-switching, overlap and noisy production speech remain non-gating quality follow-ups).
- [x] Establish corpus provenance and governance tooling (VP-0026; versioned manifests, license/consent-basis metadata, checksums, public/customer separation, deletion/redistribution policy and independent annotation diagnostics are implemented. Private consent collection and adjudication are external quality-program activities).
- [x] Pin and execute the 100-item Persian FLEURS Test baseline on immutable dataset revision `6989e5bd2dc37546a93ae5d857bc04325e6a3738`; the committed corpus manifest records the source-file SHA-256 and CC BY 4.0 attribution. Faster-Whisper Small and Medium CPU/INT8 results are committed under `benchmarks/results/` (Small: normalized WER/CER 52.24%/16.43%, RTF 0.1652; Medium: 32.25%/9.34%, RTF 0.5934). These are comparative read-speech results, not production-quality acceptance.
- [x] Execute the full Neyshekar V6.0 ASR Test split (Issue #429 / VP-0080). Main-branch run [#49111327250](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49111327250) completed successfully on `b6c47f2a3b32dc957eb54c85bc5ed6199cb25faa`; its aggregate-only artifact `neyshekar-v6-asr-aggregate` (artifact `16678830167`, SHA-256 `4855486521778aac9dbc3447233200ceeb3feff01ca03eaf40a9169d357ebe03`) records all 2,149 test rows / 30 speakers, 1,886 validation rows / 26 speakers, zero validation/test speaker overlap, four pinned test-shard SHA-256 values and split fingerprint `028f379ceb31ae11004d3fd6ffb3e6f93d3f938cbac55f4dcbd69753da880629`. Faster-Whisper Small CPU/INT8 at immutable revision `536b0662742c02347bc0e980a01041f333bce120` completed 2,149/2,149 samples with zero failures/rejections; normalized WER/CER 61.22%/20.11%, raw WER/CER 71.65%/22.25%, RTF 0.3361, p50/p95 latency 2.045s/3.112s. Dataset revision `30696ada746a66bb3047c984744b5ecfd60fe4e9` (CC0-1.0); train split was not downloaded and train/test disjointness relies on the upstream V6.0 split contract. No per-item audio, references, hypotheses, sample IDs or speaker IDs were published; no hosted inference or production-quality claim is made. Benchmark run and exact-head CI passed. Existing 6+6 controlled diarization proxy clips remain a separate task.
- [x] Compare local Faster-Whisper Small and Medium on the same pinned FLEURS split with recorded model revisions, checksums and runtime metrics; preserve hosted-provider execution as a separate opt-in.
- [ ] Run any hosted-provider benchmark only after explicit data-egress approval and spend authorization; no live hosted call or paid inference is claimed.

**Repository exit gate (complete):** Speech contracts, adapters, validation, reproducible public-proxy evaluation and provenance are implemented and CI-verified. Real-world quality on consented natural speech remains an explicitly unclaimed product-quality follow-up.

## Phase 3 — Structured Intelligence

- [x] Define versioned extraction schemas and evidence/provenance contracts (VP-0027; typed v1 schemas, immutable claim contracts, exact Unicode evidence offsets, provenance validation, and regression tests are implemented; see the work ledger and CI evidence).
- [x] Implement structured extraction pipeline and deterministic safety gates (VP-0028; provider-neutral typed extraction, source-resolved evidence spans, prompt-injection isolation, append-only tenant-RLS persistence and four-fixture Qwen3 smoke are verified. Synthetic exact-match scores are integration evidence only, not human-reviewed Persian quality metrics).

**Repository exit gate (complete):** Structured outputs pass schema, evidence and provenance checks; deterministic synthetic integration tests verify safety. Human-reviewed semantic quality remains a separate, non-gating product-quality follow-up.

## Phase 4 — Knowledge and Retrieval

- [x] Implement tenant-isolated transcript persistence and lifecycle (VP-0029; schema, forced RLS, append-only grants, source-asset deletion cascade, atomic revision create/read APIs, identical-retry idempotency, conflicting-content rejection, concurrent-writer and cross-tenant write/read tests; GitHub Actions run 44805144386 passed).
- [x] Expose tenant-scoped lexical transcript search through Go HTTP API and MCP with a separate `transcript:read` scope, Persian query normalization, bounded pagination, transcript/asset/revision/language/speaker/time filters, PostgreSQL RLS and safe provenance (PR #111).
- [x] Expose complete ingestion result retrieval by session ID with a dedicated `transcript:result:read` scope, immutable revision pinning, bounded pagination, audit events and cross-tenant denial (Issue #303; PR #305 merged as `3d13d239bafe4e825d58e01f420dd5912b56034f`; exact-head API/PostgreSQL and repository integration checks passed).
- [x] Complete tenant-scoped lexical transcript search and deterministic query-normalization regression coverage (VP-0030; see work ledger and CI evidence).
- [x] Implement tenant-scoped hybrid/semantic retrieval foundations (VP-0031; PostgreSQL FTS + pgvector, deterministic RRF, Persian normalization, provenance, RLS, deletion and evaluator tests. Human-judged relevance metrics and production model selection are non-gating quality follow-ups).
- PostgreSQL/pgvector was selected and implemented; evaluating dedicated vector engines is an optional future architecture exercise, not a milestone gate.

**Repository exit gate (complete):** Retrieval enforces tenant permissions and provenance with deterministic evaluator coverage. Human-judged relevance metrics and production embedding selection remain non-gating quality follow-ups.

## Phase 5 — Adaptive Model Intelligence

- [x] Build model/provider capability registry (VP-0032; immutable typed capability metadata now includes language/features, locality, cost/audio limits, explicit remote data-egress and deployment requirements, deprecation/replacement and rollback metadata. Remote egress and deprecated-model discovery fail closed by default; no guessed provider claims are shipped).
- [x] Implement policy-based adaptive routing with quality floors, privacy and budget controls (VP-0033; allowlisted routing requires fresh measured task-quality evidence and enforces availability, quality, latency, locality and cost constraints; bounded deterministic fallbacks and content-free audit metadata are covered by tests. Process-local and opt-in PostgreSQL breakers are integrated; PR #127 adds crash-recoverable five-minute half-open probe leases with stale-token fencing. Exact-head and post-merge CI evidence is recorded in the work ledger. Live hosted-provider activation, production migration/grants, external outage-alert delivery and real-workload quality optimization remain deployment/provider follow-ups, not repository acceptance gates; no hosted provider is enabled and the test budget remains USD 0).
- Add structural and semantic quality gates.
- Measure latency, cost, availability, and quality per task/model.
- Calibrate routing from evaluation evidence; keep policy changes auditable.

**Repository exit gate (complete):** Routing decisions enforce declared capability, evidence freshness, privacy/egress, cost and breaker policies with deterministic tests. Production task-quality optimization requires separately supplied evaluation data and is not claimed.

## Phase 6 — Autonomous Operations

The first PostgreSQL-native workflow journal is a bounded sequential proof of concept that complements the ingestion queue; it is not yet the final orchestration-engine selection. See [durable workflow architecture](architecture/durable-workflows.md) and [ADR-0034](decisions/ADR-0034-postgres-native-workflows.md).

- [x] Implement durable workflow orchestration (VP-0034; PostgreSQL 16 tenant-RLS journal, bounded retries, lease fencing, cancellation, approval pause/resume, worker and STT handler, replay-safe transcript reuse, cross-instance lease reclaim, 16-worker unique claims, repeated 8-worker contention across 64 workflows, graceful worker stop and disposable PostgreSQL backup/restore with tenant-RLS verification are covered by GitHub Actions. ADR-0034 records the PostgreSQL-native decision and alternatives. Hardware-specific throughput, host-level systemd drills, production backup RPO/RTO and production restore exercises are explicitly outside this repository milestone; the optional benchmark harness is non-gating).
- [x] Add bounded self-healing for known transient repository/lease failures (PR #108; credential-safe logs and capped exponential backoff).
- Future enhancement (non-gating): automatically detect additional regression classes and open evidence-rich remediation tasks.
- [x] Implement privacy-safe observability and CI-verified alert rules (VP-0035; tenant-safe aggregates, content-free STT events, OTLP SDK bootstrap, pinned Collector/Prometheus config, synthetic OTLP delivery, Prometheus scrape and promtool alert-firing tests pass in GitHub Actions. Live notification delivery and staging SLO measurement are deployment-specific and non-gating).
- [x] Build verifiable release artifacts and provenance (VP-0036; reusable release-candidate workflow ran successfully on main, built Linux amd64/arm64 binaries, CycloneDX SBOM, manifest and checksums, verified GitHub attestations for every artifact, and uploaded the release bundle. Production canary/rollback and customer traffic are deployment concerns, not repository gates).
- [x] Add bounded autonomous maintenance workflows (VP-0037; grouped Dependabot and vulnerability checks remain PR-only; main ruleset requires PRs and strict Python/Go checks, resolves review threads, blocks deletion/force-push and has no bypass. Durable workflow actions support actor-attributed human approval, rejection and cancellation; SIGTERM/SIGINT safe-stop is tested. Reverts remain auditable PRs; no auto-approval, auto-merge or general autonomous coding agent).
- Dependency/security updates and compatibility checks are automated through PR-based workflows; direct pushes and auto-merge remain disabled.

**Repository exit gate (complete):** Maintenance proposals are PR-based, protected by required checks, and durable operations have actor-attributed approval, cancellation and safe-stop controls. This does not claim a general autonomous coding agent or production approval service.

## Cross-phase quality gates

Security, privacy, accessibility, observability, reliability, cost controls, and documentation are continuous requirements—not deferred features.


## CI-only milestone policy (2026-11-25)

Repository milestone acceptance must be reproducible through GitHub Actions and repository-controlled fixtures. Do not leave a milestone blocked on a user-run command, a private/target hardware benchmark, a separately provisioned staging host, a production credential, a live customer integration, or a manually performed systemd drill. Replace such evidence with deterministic PostgreSQL/service integration tests, disposable containers, fault injection, workflow simulations, and GitHub artifact/attestation verification where these provide a valid proof. If no safe CI equivalent exists, explicitly exclude the deployment-specific claim from the repository milestone and document the limitation; do not claim that CI proves production deployment, real-world capacity, external alert delivery, or customer traffic behavior.

VP-0034 is complete under this policy based on the existing CI recovery, concurrency, graceful-stop and backup/restore proofs. Its hardware throughput matrix remains optional diagnostic tooling and is not a required task. VP-0032 through VP-0037 are complete for repository scope under this policy. Deployment-specific capacity, production credentials, live customer traffic, staging notification delivery and production restore objectives are explicitly excluded; CI does not imply production readiness.


## Repository milestone closure (2026-11-25)

All 46 repository work items (VP-0001 through VP-0046) are complete. Completion means the repository implementation, contracts, deterministic tests and CI evidence meet the revised repository-scoped acceptance criteria. It does **not** mean that every model is production-quality or that deployment-specific validation has occurred.

The following remain non-gating product/deployment follow-ups: frame-labelled Persian VAD data; consented natural overlapping-speech diarization data; code-switch/noisy-field language-ID evaluation; a privately sourced and adjudicated Persian extraction gold set; a human-judged Persian retrieval relevance set and selected production embedding model; live Deepgram activation (no key, USD 0 test budget); target-specific capacity and host operations; production backup/PITR/RPO/RTO; live alert delivery, staging SLOs and customer-traffic canary/rollback. Do not fabricate these data or claims to change a repository milestone status.


## Phase 7 — Product Experience

**Goal:** Turn the repository's API and worker capabilities into a practical workflow that a developer or operator can use without writing a bespoke integration.

- [x] Deliver a first-party CLI for batch audio ingestion, durable job status, and transcript search (VP-0038; streamed uploads, incremental SHA-256, existing authenticated API boundaries, bounded polling, and five-job CI validation in run 45576085075).
- [x] Add a guided local quickstart that proves API + worker + PostgreSQL + sample audio flow end-to-end without hosted-provider credentials or paid services (VP-0039; PR #142 merged as c9a9122; exact-head CI run 45581360168 passed all six jobs, including the full Docker Compose sample-ingestion flow).
- [x] Expose hybrid retrieval through a versioned authenticated API/MCP contract (VP-0040; PR #146 merged as `97df157`; exact-head CI run `45589072997` and post-merge main CI run `45589337613` passed all six jobs). The private local sidecar, explicit idempotent revision indexing, transcript:read/transcript:index scopes, immutable SHA-256 model version, explicit 384-dimension contract, and fail-closed readiness behavior are in `main`.
- [x] Deliver a tenant-scoped operational summary API and first-party CLI health view (VP-0041; PR #144 merged as `f353875`; exact-head CI run `45590134481` and post-merge main CI run `45590454724` passed all six jobs). Requires dedicated `operations:read`, bounds activity windows to seven days, exposes queue age/retry/dead-letter aggregates only, preserves tenant RLS, and does not create metrics snapshots or extend retention.

**Product boundary:** These are additive product-experience milestones, not a reason to reopen completed repository implementation items. Do not select a production embedding model, enable remote data egress, or claim real Persian quality without the corresponding evidence and approvals.


## Phase 7 closure (2026-11-25)

VP-0038 through VP-0041 are complete for repository scope:
- VP-0038 first-party CLI: PR #141, merge commit `e79d797`.
- VP-0039 guided local quickstart: PR #142, merge commit `c9a9122`.
- VP-0040 authenticated hybrid retrieval API/MCP: PR #146, merge commit `97df157`.
- VP-0041 tenant-scoped operational summary API/CLI: PR #144, merge commit `f353875`.

Completion is backed by exact-head CI and post-merge CI. It does not establish production deployment readiness, external alert delivery, a production STT provider, or human-validated Persian quality. The remaining external evidence gates are issues #32 (adjudicated Persian extraction gold set), #47 (consented natural-conversation speech corpus), and #48 (human-judged retrieval relevance). Do not fabricate evidence or close those issues without the required consented data and human adjudication.

## Phase 8 — Operational Readiness

**Goal:** Make runtime dependencies and failure states observable to deployment tooling without confusing repository evidence with production proof.

- [x] Add unauthenticated, content-free API liveness/readiness probes; verify PostgreSQL connectivity and core schema; wire an image healthcheck and gate local worker startup on API readiness (VP-0042; PR #148; exact-head CI run `45606622379` passed all six jobs, including 474 Python tests, Go/PostgreSQL integration and Docker Compose sample-ingestion E2E).
- [x] Add tenant-scoped worker process heartbeats and privacy-safe active/stale/idle/busy aggregates to the operations API; keep process liveness independent from job-lease renewal and record busy age without exposing worker IDs (VP-0043; PR #149 merged as `eee1bf3`; exact-head CI run `45612304573` passed all six jobs and post-merge main validation run `45613094434` passed all six jobs).
- [x] Add optional shared S3-compatible object storage behind the existing object-store port; preserve local storage as the default and enforce tenant-scoped immutable keys, checksum verification, bounded retries and explicit encryption (VP-0044; PR #152 merged as `ee19b92`; exact-head CI run `45615557588` passed all seven jobs, dependency audit run `45615557541` passed both audits, and post-merge main validation run `45615847663` passed all seven jobs).
- [x] Replace the shared POSIX upload-staging dependency with a versioned S3-backed contract between the Go API and Python worker; preserve local staging as the default, verify tenant/size/SHA-256, retain retryable sources and reconcile terminal staging (VP-0045; core PR #155 merged as `ccbe90c`; exact-head CI run `45624282856` passed all seven jobs, dependency audit `45624282950` passed both audits, and post-merge main validation run `45624632771` passed all seven jobs; separate-container E2E PR #156 run `45625810038` passed all seven jobs and proved public API upload, Python queue processing, staging deletion and durable-object retention without a shared volume; post-merge main validation run `45627617352` passed all seven jobs).

**Operational boundary:** In S3-compatible mode, the Go API and Python worker have been verified in separate containers without a shared POSIX staging or object volume (VP-0045). Local filesystem staging remains the default for the guided quickstart and single-node development. Worker heartbeats show tenant-scoped process liveness, not semantic processing progress or automated paging. API readiness, worker heartbeats and disposable Silo integration do not prove production cloud durability, real-account IAM isolation, queue drain SLOs, retrieval model availability, backup RPO/RTO, multi-region replication or customer-traffic capacity.

**Completed staging milestone — VP-0045 (Issue #153):** PR #155 merged the S3-backed staging protocol and PR #156 added the separate-container E2E. Exact-head validation run `45625810038` passed all seven jobs; the test uploaded and processed a generated WAV through the Go API and Python worker, then proved terminal reconciliation removed the staging object while retaining the durable audio object with its checksum. See [ADR-0045](decisions/ADR-0045-shared-upload-staging.md). Local staging remains the quickstart default.

**Phase 8 complete — VP-0042 through VP-0046:** VP-0046 (issue #157) is complete for repository scope. PR #158 (`0ee0756`) separates API staging and worker durable-object credentials and proves denied durable-object access (7/7 exact-head CI). PR #159 (`a22c7e6`) adds content-free dependency readiness, lifecycle safety validation and separate versioned-bucket recovery (7/7 exact-head CI and 7/7 post-merge main CI). PR #160 (`0c61824`) adds transient read and cleanup-retry fault injection (7/7 exact-head CI). Post-merge main run `45641155682` passed all seven jobs. PR #360 now implements exact-key deletion of all historical versions and delete markers. The disposable Silo integration profile enables active-bucket versioning and verifies the purge path with the worker identity for both tenant and staging prefixes; the API staging identity hard-deletes versions only under staging/v1/*, while the worker identity handles staging/v1/* and tenant/*. Production versioning remains gated on #339's explicit tenant/staging noncurrent-retention policy and target-provider evidence; off-host backup copies and actual expiry execution remain unknown/retained until verified. See [issue #157](https://github.com/mojtaba-arvin/voxpipe/issues/157) and [ADR-0046](decisions/ADR-0046-s3-deployment-recovery.md).

**Next product work:** Automated evaluation is now the next repository phase. Human gold and natural-conversation evidence remain separately gated; neither may be simulated to close the product follow-ups.

## Phase 9 — Automated Evaluation Baselines (M1)

**Goal:** Build reproducible, repository-controlled silver evaluation paths for extraction, retrieval and speech, with clear provenance and no paid inference dependency.

- [x] Add the manual evaluation workflow skeleton, optional disclosure helper and always-run aggregation structure (VP-0047 / issue #164; PR #187 merged; exact-head CI run #45674932520 passed all seven jobs).
- [x] Define separate conversation/retrieval schemas and a bounded `CORPUS_PATH` loader with a five-record synthetic placeholder (VP-0050 / issue #167; PR #188 merged; exact-head CI run #45675967734 passed all seven jobs).
- [x] Speed up dependency installation and add static model caching where useful (VP-0048 / issue #165; PRs #199 and #204 merged; exact-head run #45751421748 measured uv 0.13.10 cold install 0.6080s and warm install 0.0793s, 7.6671x for 20 packages. This is install-cache evidence, not a total CI speedup claim).
- [x] Measure CPU feasibility for the selected ASR model before enabling heavyweight model jobs (VP-0049 / issue #166; PR #201; exact-head smoke run #45748520630 used a 15.0512s publisher English sample on 4 CPU cores, RTF 0.5084, peak RSS ~6.2 GiB. This is English CPU feasibility, not Persian quality evidence).
- [x] Complete deterministic extraction generation, silver labels and micro/macro metrics (VP-0051–VP-0053 / issues #168–#170; PR #189 merged; exact-head CI run #45678455375 passed).
- [x] Wire and verify the `eval-32` job, artifact upload and disclosure to #32 (VP-0054 / issue #171; PR #197 exact-head evaluation run #45747200458 uploaded `extraction-silver-baseline` and posted the disclosure. 120 synthetic conversations; micro/macro F1 1.0000 is template-label agreement, not human gold or production accuracy).
- [x] Complete deterministic retrieval query generation, heuristic qrels and test-split Recall@5/MRR/nDCG@5 metrics (VP-0055–VP-0057 / issues #172–#174; PR #191 merged; exact-head CI run #45681362570 passed).
- [x] Wire and verify the `eval-48` job, artifact upload and disclosure to #48 (VP-0058 / issue #175; PR #197 exact-head evaluation run #45747200458 uploaded `retrieval-silver-baseline` and posted the disclosure. 120 generated queries over a five-passage placeholder, with heuristic qrels; metrics validate pipeline wiring only, not human relevance).
- [x] Generate Persian synthetic TTS overlap fixtures with exact synthetic timing annotations (VP-0062 / issue #179; PR #194 merged; exact-head run #45685985373 verified both pinned voice assets, generated 50 conversations and uploaded audio-free annotations/manifest. No natural-speech or distinct-speaker diarization claim).
- [x] Replace the vulnerable legacy Qwen ASR package with a pinned native Transformers evaluator (VP-0060; PR #208 merged as `54dc9c7`; exact-head validation run #45778111718 passed all nine jobs and dependency audit #45778111759 passed both jobs. The evaluator was subsequently exercised on the official Common Voice Persian 27.0 archive in exact-head run #46998678744; see the completed M1 acceptance evidence below. The English CPU smoke remains feasibility evidence only).
- [x] Download and validate the official Common Voice Persian 27.0 full archive (VP-0059 / #176; PR #225; run #46019633908; checksum and inventory verified, archive removed after use).
- [x] Complete bounded Persian Qwen3-ASR execution (VP-0060 / #177; exact-head run #46998678744 on `5092676595317c623752500df873a9417626c08d`; 50/50 independent Persian LID accepts, 50/50 non-empty hypotheses; WER 0.740741, CER 0.341772).
- [x] Complete same-manifest Persian WhisperX forced alignment (VP-0061 / #178; same run and manifest SHA-256 `340b9642163f1c54b59a22d2e11ffbfcbfaf0606d3f95956e8fd3650aca9040f`; 50/50 clips and 334/334 words aligned, zero timestamp failures; diarization remains unevaluated).
- [x] Generate controlled synthetic TTS overlap fixtures (VP-0062 / #179; PR #194; audio-free annotations only).
- [x] Complete Group C and cross-group aggregation plumbing (VP-0063/#180 and VP-0064/#181; PR #213; branch outcomes remain explicit success/failure/skipped and never treat skipped evidence as a pass).

**M1 status:** Complete for repository delivery. Trusted exact-head full-archive run [#46998678744](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46998678744) uploaded aggregate/provenance artifact `15672694080` only. PR #248 merged to main as `f24fd318b543a913e0e79525d2b7ee3feb3a5a94`; issues #176/#177/#178/#180/#181/#236 are closed. The result is a bounded, model-filtered scripted-read-speech execution baseline: WER 0.740741 / CER 0.341772 is weak diagnostic accuracy, not a quality pass or representative population estimate. WhisperX achieved 100% operational coverage on the same manifest, but this is not gold timestamp accuracy. No natural-conversation, human-gold, diarization, medical or production-accuracy claim is made.

**M1 interpretation boundary:** Silver labels, synthetic templates, heuristic qrels, Common Voice read-speech and TTS overlap fixtures are pipeline evidence only. They do not establish human-reviewed Persian extraction/retrieval quality, natural conversational performance, medical readiness or production accuracy. Keep heavyweight evaluation workflows manual; no paid inference APIs or real customer data are permitted.

## Phase 10 — Human Gold Upgrade Path (M2; not planned)

**Decision (2026-11-27):** Human-gold annotation and natural-conversation acquisition are not planned as VoxPipe repository-delivery work under the current project scope. VP-0065–VP-0069 are cancelled, and Issues [#182](https://github.com/mojtaba-arvin/voxpipe/issues/182)–[#186](https://github.com/mojtaba-arvin/voxpipe/issues/186) were closed with explicit not-planned decisions because independent annotator recruitment, an approved human-judgment corpus, and consented natural Persian conversation are not available within the project's resources.

- Do not present annotator recruitment, Cohen's kappa, human retrieval judgments, natural-conversation acquisition, or natural-audio diarization as active unchecked repository tasks or release gates.
- Keep synthetic/template labels, heuristic qrels, read-speech, and generated overlap fixtures explicitly classified as silver or operational evidence; none is human gold.
- Do not fabricate consent, annotators, judgments, or quality metrics, and do not substitute synthetic/read speech for natural conversation.
- The umbrella quality issues [#32](https://github.com/mojtaba-arvin/voxpipe/issues/32), [#47](https://github.com/mojtaba-arvin/voxpipe/issues/47), and [#48](https://github.com/mojtaba-arvin/voxpipe/issues/48) may continue to track future quality goals; their status does not block repository milestones.
- Phase 12's user-owned local corpus evaluation is a private BYOD workflow. User-provided references remain user-supplied evaluation material and do not become human-gold labels by virtue of running the evaluator.

See [Product direction and delivery plan](PRODUCT_DIRECTION_2026-12.md) for the current quality and data-governance boundaries. Reopen this phase only with separately funded annotation resources, approved corpus provenance, and explicit participant consent/privacy review.

**Exit:** No Phase 10 repository milestone is active; current repository delivery proceeds through the operational gates in Phase 11 and the user-owned evaluation path in Phase 12.


---

## Product-direction refresh — 2026-12-03

The current product boundary and delivery status are maintained in [Product direction and delivery plan](PRODUCT_DIRECTION_2026-12.md). M1 is complete: exact-head run #46998678744 passed 50/50 Qwen and same-manifest WhisperX alignment, and PR #248 is merged. The WER/CER remains weak model-filtered read-speech diagnostic evidence, not a quality pass. Human-gold pilot #279/#302 is not planned. Local erasure #304 is complete; provider/backup/legal-hold guarantees remain deployment-specific. OCI security remediation and protected-tag publication are complete in `v0.1.3`; issues #326 and #286 are closed.

VoxPipe remains independent of Ghif and any mobile client. External product integration must use a provider-neutral adapter; account, device and recording lifecycle are out of scope.


## Phase 11 — Operational and Release Hardening

**Goal:** Keep repository-level operational controls verifiable while preserving explicit boundaries around production evidence and versioned releases.

- [x] Optimize CI execution and workflow cost (VP-0070 / issue #233; merged PR evidence and measured install/runner changes are recorded in the work ledger).
- [x] Establish and enforce commit message policy (VP-0071 / issue #250; required aggregate check and ruleset evidence are recorded in the work ledger).
- [x] Investigate high Persian Qwen3-ASR error rate (VP-0072 / issue #274; bounded 50-clip read-speech diagnostics completed without causal or production-quality claims).
- [x] Close the human-reviewed Persian read-speech benchmark proposal as not planned (VP-0073 / issue #279); no human annotators or gold metrics are claimed.
- [x] Verify provider-only legal-hold scope after local erasure (VP-0074 / issue #356).
- [x] Implement repository-owned pgBackRest scheduling, persistent cadence, backup-health reporting and alert checks (VP-0075; PRs #365/#366/#373; exact-head and post-merge CI passed). Issue #361 remains deferred for owner-approved off-host setup in #362 and repeated representative-volume RPO/RTO drills; synthetic CI timing is not production evidence.
- [x] Purge all S3 object versions and delete markers during hard erasure (VP-0076 / issue #359).
- [ ] Verify production object-storage retention and expiry guarantees (VP-0077 / issue #339); repository/Silo tests are complete. PR #420 adds a schedule-only GitHub Actions artifact-expiry audit after an eight-day observation threshold. PR #441 merged as `ac46ad2b603db489fd206321ec2c540a200f0c79` and fixes a false positive: an elapsed `expires_at` timestamp is not accepted while the artifact remains listed and is not explicitly marked expired; only GitHub's `expired: true` state or absence from the artifact API after the observation threshold is accepted. PR-head validation passed workflow lint, synthetic backup creation and independent-runner restore; post-merge Validate run [#49140031503](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49140031503) passed on the exact merge SHA, including Python/PostgreSQL, Go/PostgreSQL, OpenTelemetry runtime and Collector/Prometheus, workflow lint, PostgreSQL backup/restore and pgBackRest PITR. No matured scheduled expiry observation is recorded yet. Artifact #16628302600's configured expiry at 2026-12-19T17:11:08Z is not observed expiry. This GitHub Actions audit does not prove S3-provider expiry, production replication, Object Lock, recovery-key handling, off-host object recovery or RPO/RTO; these still require target-operator evidence.
- [x] Complete OCI release image vulnerability remediation without weakening scanner policy (VP-0079 / issue #326). PR #403 merged at `4720567be6f06c5e1148e34fbe116dc724f616e5`; exact-head Validate #48777262290 and Runtime integration #48777262169 passed. Protected-main preflight [#48788982784](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48788982784) verified all eight API/worker/PostgreSQL/BusyBox × amd64/arm64 reports, expected architecture metadata and zero fixable HIGH/CRITICAL findings. The protected `v0.1.3` Publisher recovery [#48948133524](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48948133524) passed rescans, digest-based Compose smoke, SBOM generation, provenance verification, immutable tag promotion and Release publication. Issue #326 closed after this exact evidence was recorded on #286.
- [x] Complete repository-verifiable cross-class backup/erasure restore consistency (VP-0081 / issue #431); PR #432 merged as `a3ea9e62abc63afea793f715c10ad996eeb958e1`. Exact-head repository validation run #49054742654 and runtime integration run #49054742600 passed on `6fe72e6281d4b04a5971536ab3dcad511e0def2a`, including PostgreSQL backup/restore, pgBackRest PITR and S3-compatible integration. The synthetic fixture restored accepted erasure/provider-retention records, replayed erasure against the independent media object, preserved tenant RLS, and retained `backup_retention=unknown`. Production cross-class guarantees, object-storage expiry and off-host recovery remain separate evidence gates; backup dispositions stay `unknown` / `retained_by_policy`.
- [x] Reconcile the current delivery snapshot and branch inventory (Issue #437 / PR #438, merged 2026-12-13; latest verification refreshed under #526). Live 2026-12-18 state: protected `main` at `ecbd57b7facc2a7249e8ab613c44d72021897cb6` is the sole branch; branch pagination is exhausted and no VoxPipe PRs are open. Exact-head main Validate #50292713561 and PR #533 Validate #50322640225 / Runtime integration #50322640141 passed. PR #525 merged the corrected Gateway consumer pin; PR #528 then recorded the verified repository-administration audit without changing runtime code or branch protection. Current-main Validate #50262667572 passed Python/PostgreSQL, Go/PostgreSQL, PostgreSQL backup/restore, pgBackRest PITR, OpenTelemetry, workflow lint and required aggregate checks. The nine historical non-default refs remain absent after individually verified Gateway RC8 GH-005 requests; batch authorization [Gateway Issue #7696](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7696) and per-ref terminal results [#7698](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7698), [#7699](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7699), [#7700](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7700), and [#7702–#7707](https://github.com/mojtaba-arvin/github-agent-gateway/issues/7702) document the guarded cleanup. All changed paths were preserved on main; no unique content was discarded and no archive tags were created. The current snapshot does not close #327/#339/#361/#362 or establish production backup guarantees.
- [x] Exercise encrypted pgBackRest PITR against a disposable, versioned Silo bucket over TLS (VP-0082 / issue #362; PR #444 merged as `37a012c3409d5f3c9dce6d4b8f9809ab48903a42`; exact-head Validate #49252104652, Runtime integration #49252104583, and Off-host recovery #49252104606 passed on `4599d1d0bdcc86b862e0c26223d1f47b78d41273`). This proves the repository's S3-compatible CI path only; it does not prove production immutability, independent key escrow, provider expiry, or representative RPO/RTO.
- [ ] Complete production off-host pgBackRest S3 recovery, immutability, and recovery-key validation (issue #362); requires an operator-approved isolated target profile and separately managed recovery material.
- [ ] Complete the final Intel macOS downstream product E2E and native Simulator acceptance (VP-0083 / issues #481, #500, #505 and #511). Compiler remediation and repository-side regression tests are merged. The current delivery snapshot is based on protected VoxPipe main `ecbd57b7facc2a7249e8ab613c44d72021897cb6`. Protected-main Validate [#50292713561](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50292713561) and PR #533 exact-head Validate [#50322640225](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50322640225) plus Runtime integration [#50322640141](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50322640141) passed. A fresh live inventory on 2026-12-18 confirms that protected `main` is the only branch and there are no open VoxPipe pull requests. The accidental no-change ref cleanup request [Gateway #8861](https://github.com/mojtaba-arvin/github-agent-gateway/issues/8861) is closed and the ref is absent; the nine historical refs remain absent after the individually verified GH-005 cleanup recorded in Gateway Issue #7696 and results #7698, #7699, #7700 and #7702–#7707. The work ledger remains at 83 items: 76 done, 6 cancelled/not planned, and VP-0083 in review. The active downstream consumer is iOS PR [#292](https://github.com/mojtaba-arvin/ios-sim-call-recorder/pull/292), currently at head `2959f9b0de4a177e017dde5fadb0468a0b571538` (iOS issue #248); its documented VoxPipe source pin is `140be68e2150ebef95d5a90f882c691bd0b8619b`, a runtime-equivalent ancestor of current documentation-only main. On exact iOS PR #292 head `2959f9b0de4a177e017dde5fadb0468a0b571538`, Release Preflight [#50362588074](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50362588074) failed in the Swift package test job; GHif product E2E [#50362588084](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50362588084) failed while creating a disposable GHif OTP challenge; Bootstrap adoption [#50362588141](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50362588141) passed. The E2E did not reach native product acceptance. Native Simulator, OTP, upload, transcript, restart and sanitized-evidence acceptance therefore remain unproven. Do not weaken commit-identity or product acceptance policy. Production backup/erasure consistency (#327), object-storage retention/expiry (#339), representative-volume RPO/RTO (#361), and off-host PITR/immutability/key recovery (#362) remain deployment/operator evidence gates; disposable CI is not production evidence. Keep VP-0083 in review until the current downstream workflow completes the full native OTP, upload, transcript, restart and sanitized-evidence assertions and all required checks pass.

**Release boundary — v0.1.3 published:** Release [VoxPipe v0.1.3](https://github.com/mojtaba-arvin/voxpipe/releases/tag/v0.1.3) was published from source commit `44bdc6be5827c5574b0e4707f20aba04fdb97c0d`; recovery Publisher run [#48948133524](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48948133524) succeeded after reusing the original attested candidate digests from run #48944461157. Published index digests: API `sha256:c6b8d661f5f272f0356ec8c4ded207efe2623db797914abac1336d677f22b23e`, worker `sha256:959a7b11cb190b36e681b24887641952bd53021b24376276fd5425e9edbbb3dc`, PostgreSQL/pgvector `sha256:edd89c512b82a1d7d42dd10ac99d8a92f0dc9635b867c0ef75e7ac67ee61084b`. The release contains the OCI manifest, CycloneDX SBOMs, checksums and binary assets. The immutable `v0.1.0` and `v0.1.1` tags were not moved or recreated. Issues #286 and #326 are closed. Production backup/DR, off-host PITR, Object Lock/key recovery and provider expiry remain separate operator-evidence gates in #327/#339/#362; disposable CI and release evidence do not establish production guarantees.

---

## Phase 12 — User-Owned Local Corpus Evaluation

**Goal:** Let a self-hosted user evaluate an authorized local audio corpus without requiring maintainers to acquire, host, or publish that corpus. This is a private product-use workflow, not a new benchmark or human-gold program.

- [x] Record the VoxPipe-specific BYOD boundary and roadmap in [docs/data-enablement-roadmap.md](data-enablement-roadmap.md) (Issue [#380](https://github.com/mojtaba-arvin/voxpipe/issues/380); closed as completed).
- [x] Implement local corpus evaluation in [#378](https://github.com/mojtaba-arvin/voxpipe/issues/378), reusing the existing tenant-scoped ingestion, speech-corpus-manifest.v1, corpus governance, local ASR adapters, and WER/CER scorer (PR #382).
- [x] Preserve manifest v1 compatibility; use a separate versioned local resource mapping, root-confined paths, symlink rejection, and SHA-256 verification.
- [x] Keep local inference/offline execution as the default. Hosted-provider egress requires separate explicit data-egress and spend opt-in.
- [x] Keep raw audio, reference transcripts, and per-item hypotheses private and out of GitHub, CI artifacts, telemetry, and public reports.
- [x] Bind aggregate metrics to corpus revision, resource hashes, split, model/provider revision, normalization, runtime settings, and scoring protocol.

**Exit gate — complete for repository scope:** PR #382 merged at `6f1323bab8daf36057458c9d22580d3c3391a9ad`. Exact-head Validate run [#47771949592](https://github.com/mojtaba-arvin/voxpipe/actions/runs/47771949592) and Runtime integration run [#47771949593](https://github.com/mojtaba-arvin/voxpipe/actions/runs/47771949593) passed on `134c91d84403269e53599d82f888dc8943f4bf83`; post-merge main runtime checks passed in [#47838610640](https://github.com/mojtaba-arvin/voxpipe/actions/runs/47838610640), with the pinned WhisperX CPU runtime and guided quickstart follow-up passing in [#47858437487](https://github.com/mojtaba-arvin/voxpipe/actions/runs/47858437487). Issue #378 and architecture issue #380 are closed. This does not alter the pinned FLEURS baseline, establish human-gold status, or support natural-conversation, diarization, overlap, medical, or production-quality claims.

**Dependency boundary:** This phase does not reopen human-gold or natural-conversation acquisition work that was closed/not planned. It is independent of OCI publication and operational backup/security gates.


## V3 integration contract — repository scope

- [x] Define and enforce the provider-neutral external orchestrator execution boundary against the existing authenticated Consumer API (Issue #453; contract: [external-orchestrator-execution.md](architecture/external-orchestrator-execution.md)). PR #454 merged the contract; PR #456 added OpenAPI operation/scope and lifecycle conformance tests; PR #457 corrected and tests the returned relative `upload_url` semantics. Exact-head validation and runtime integration passed for both conformance PRs, and post-merge main validation passed after PR #456. The contract covers durable submission, separate byte transfer, idempotency, status observation, immutable result pagination, cancellation, erasure, least-privilege scopes, and adapter conformance. It does not claim webhooks, streaming, chunk-resumable uploads, a public SDK, exactly-once external side effects, or stable-v1 compatibility.
- [ ] Implement and independently exercise a concrete external orchestrator adapter only when a supported target/runtime and its authorization model are selected. Do not invent a Ghif-specific integration or accept caller-controlled tenant/provider/model/storage fields.


## Downstream VP-0083 status refresh — 2026-12-19

The active native iOS consumer integration is [PR #315](https://github.com/mojtaba-arvin/ios-sim-call-recorder/pull/315), exact head `be2a29fb760952ca941956951df12f2789aa1ab5`. Release Preflight [#50435170514](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50435170514) concluded successfully with only commit-message validation executed; Swift, commit-identity, XCTest, backend, Terraform, audio-analyzer and repository-policy jobs were skipped, so this is not a full preflight pass. Product E2E [#50435134350](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50435134350) failed when integrated backend preparation exceeded 2,400 seconds (exit 124) during Docker image preparation; native Simulator, OTP, GHif-only WAV upload, transcript projection, restart restoration and sanitized-evidence assertions were not reached. The last visible build activity was the VoxPipe PostgreSQL runtime package upgrade; the timeout alone does not isolate a VoxPipe runtime defect. PR #315 remains open/blocked and independent human review [#313](https://github.com/mojtaba-arvin/ios-sim-call-recorder/issues/313) remains outstanding. Keep VP-0083 in `review`. Production evidence gates #327, #339, #361 and #362 remain deferred and unchanged.

## Current delivery state supersession — 2026-12-19 (Issue #542)

This dated snapshot supersedes older historical branch/PR inventory and downstream-consumer statements in this file where they conflict with the live state below; historical evidence is retained for auditability.

- Protected `main` is at `0f86d3dc8c4742adbfc4f814c8a51c3f93ba2e38` after [PR #541](https://github.com/mojtaba-arvin/voxpipe/pull/541) merged by squash/auto-merge. The PR reconciles the machine-readable VP-0083 acceptance criterion with active downstream iOS [PR #315](https://github.com/mojtaba-arvin/ios-sim-call-recorder/pull/315), integration issue #248, and independent human review [issue #313](https://github.com/mojtaba-arvin/ios-sim-call-recorder/issues/313). VoxPipe [issue #540](https://github.com/mojtaba-arvin/voxpipe/issues/540) closed automatically.
- Exact-head VoxPipe Validate [run #50465370954](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50465370954) and Runtime integration [run #50465370895](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50465370895) completed successfully. This verifies the scoped repository CI for the documentation change; skipped unrelated test suites are not represented as executed.
- The complete live branch inventory contains only protected `main`; no VoxPipe pull requests are open. The PR #541 work branch was removed after merge.
- VP-0083 remains `review`: the downstream native Simulator, real OTP, GHif-only WAV upload, actual VoxPipe transcription visible in Ghif, app-restart restoration, sanitized evidence, and independent human review gates are not satisfied by this documentation merge. The active consumer is iOS PR #315, latest observed head `a3243d280050b672576daf9759adf57b97501871`; its E2E workflow pins VoxPipe runtime source `ecbd57b7facc2a7249e8ab613c44d72021897cb6`, an ancestor of the current documentation-only main and runtime-equivalent to it. Exact-head Release Preflight #50465386708 passed; newer full Preflight #50465290158 and Product E2E #50465290130 were still running at this snapshot. The E2E had completed guardrail tests and was setting up Intel macOS Docker Desktop; integrated backend, native Simulator, OTP, upload, transcript, restart and sanitized-evidence assertions remained pending. Independent human review issue #313 remains open with no submitted review. Re-check live workflow outcomes before any acceptance decision.
- Production/operator evidence gates [#327](https://github.com/mojtaba-arvin/voxpipe/issues/327), [#339](https://github.com/mojtaba-arvin/voxpipe/issues/339), [#361](https://github.com/mojtaba-arvin/voxpipe/issues/361), and [#362](https://github.com/mojtaba-arvin/voxpipe/issues/362) remain deferred. Disposable CI and documentation reconciliation do not prove provider retention, off-host recovery, recovery-key custody, or representative production RPO/RTO.

## VP-0083 build-performance correction — 2026-12-19 (Issue #544 / PR #545)

This update supersedes the earlier downstream build-time diagnosis in the Issue #542 snapshot above. The iOS Intel macOS product E2E [run #50435134350](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50435134350) exceeded its 2,400-second integrated-backend preparation deadline. Detailed Docker build logs show the Gosu 1.20 source checkout and module verification completed in about 11 seconds, but the serial Go 1.27.5 compilation consumed **834.8 seconds**; pgBackRest native compilation consumed another 235.8 seconds. The final visible apt upgrade output was not evidence that apt itself consumed the full timeout.

VoxPipe [issue #544](https://github.com/mojtaba-arvin/voxpipe/issues/544) and [PR #545](https://github.com/mojtaba-arvin/voxpipe/pull/545) replace the repeated in-container Gosu compilation with the official upstream multi-platform `tianon/gosu:1.20` image pinned by immutable index digest `sha256:e2bba3ccdb5e9fe330a875caf827d0897c682a489b5d3cfea2b64cb55d10d2ad`. The Dockerfile copies the upstream signature-verified `/gosu` binary and verifies version 1.20 plus `gosu nobody true` at runtime. The pgvector base digest, Debian security package floors, pgBackRest source commit, and serial Ninja compilation remain unchanged. Upstream release and documented image-copy method: [Gosu 1.20 release](https://github.com/tianon/gosu/releases/tag/1.20), [installation guide](https://github.com/tianon/gosu/blob/29b939aa5bd4dc588af765b8248f6e39150d2565/INSTALL.md).

At this snapshot, protected VoxPipe `main` is `1161097832ba0a9d95c53dfa26c8505f048cfa7f` after documentation PR #543 merged. PR #545 is open at its exact code/test head `6e69fe8295f382d7dac913667afd5683ce855534`; repository Validate and Runtime integration are queued/in progress. The downstream iOS consumer remains [PR #315](https://github.com/mojtaba-arvin/ios-sim-call-recorder/pull/315), and its workflow still pins the earlier VoxPipe source `ecbd57b7facc2a7249e8ab613c44d72021897cb6`. After PR #545 merges, update that checkout pin to the new protected VoxPipe main SHA and rerun the Intel macOS product E2E. Do not mark VP-0083 done until the downstream run reaches native Simulator, OTP, GHif-only WAV upload, actual transcript projection, app-restart restoration, and sanitized evidence retention, and independent human review [iOS issue #313](https://github.com/mojtaba-arvin/ios-sim-call-recorder/issues/313) is recorded. Keep VP-0083 in `review`; production/operator evidence gates #327/#339/#361/#362 remain deferred.


## 2026-12-19 — VP-0083 OCI security re-evaluation

VoxPipe PR #545 merged to protected main as `c270a71cde5d30244af0e0b09ee2bda34d98392f`. Its source-built Gosu stage was replaced with the official upstream Gosu 1.20 binary to remove the 834.8-second Intel macOS Docker Desktop compilation. The downstream iOS workflow now builds all four exact-source VoxPipe images on Ubuntu/Linux Buildx and transfers an attested bundle to Intel macOS, so restoring the Gosu source build on Linux does not reintroduce the old Mac runner bottleneck.

The post-merge OCI security preflight [run #50468027654](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50468027654) failed under the existing strict Trivy HIGH/CRITICAL policy. Report artifact #17301848492 found:
- 1 CRITICAL and 30 HIGH Go standard-library findings in the upstream Gosu binary built with Go 1.24.6.
- CVE-2026-150246 in Debian 12 `login`/`passwd` and Debian 13 `login.defs`/`passwd` across API, worker and PostgreSQL images.
- Debian DSA-6714-1 (2026-12-15) provides fixed shadow-utils packages: Bookworm `1:4.13.1+dfsg1-0+deb12u1`, Trixie `1:4.17.5-0+deb13u1`.

Corrective work is consolidated in [PR #546](https://github.com/mojtaba-arvin/voxpipe/pull/546) and [Issue #326](https://github.com/mojtaba-arvin/voxpipe/issues/326). PR #546 rebuilds pinned Gosu 1.20 source commit `29b939aa5bd4dc588af765b8248f6e39150d2565` with the digest-pinned Go 1.27.5 toolchain on Linux Buildx, advances immutable Debian security snapshots to 2026-12-17, enforces the fixed shadow package floors in API/worker/workflow-worker/PostgreSQL, and keeps strict OCI scans. The package-inventory reproducibility audit is selectively enabled for this remediation PR; ordinary CI scheduling remains unchanged.

Exact-head CI and OCI security validation must pass before #546 merges. No image is published or promoted while the scan is failing or pending.

Downstream iOS [PR #315](https://github.com/mojtaba-arvin/ios-sim-call-recorder/pull/315) pins the earlier VoxPipe source `c270a71cde5d30244af0e0b09ee2bda34d98392f`. Its exact-head Release Preflight #50468866597 passed; Product E2E #50468785769 built all four VoxPipe images, generated the source/image manifest and provenance attestation, and uploaded the bundle. The Intel macOS product job is queued. After PR #546 merges, update the iOS checkout pin to the new protected VoxPipe main SHA and rerun the full Product E2E. Independent human review remains required by iOS issue #313; no self-review or automated review substitutes for it.

VP-0083 remains `review`. Production/operator evidence gates [#327](https://github.com/mojtaba-arvin/voxpipe/issues/327), [#339](https://github.com/mojtaba-arvin/voxpipe/issues/339), [#361](https://github.com/mojtaba-arvin/voxpipe/issues/361), and [#362](https://github.com/mojtaba-arvin/voxpipe/issues/362) remain deferred until actual provider retention, off-host recovery, recovery-key custody, and representative RPO/RTO evidence exists.

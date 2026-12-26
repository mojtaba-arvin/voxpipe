# VoxPipe product direction and delivery plan (2026-12)

**Status:** active OSS audio-intelligence engine. This document is a current decision addendum to [the executable roadmap](ROADMAP.md), not a claim that every planned capability is complete.

## Product role

VoxPipe is an independent, self-hostable audio processing and intelligence engine:

`Audio → speech/transcript → structured extraction → retrieval → evidence-backed outputs`

It owns audio processing, model/provider adapters, evaluation, transcript/segment/speaker data contracts, structured extraction, retrieval, provenance, and its own deployment/runtime boundary.

It does **not** own end-user accounts, mobile device registration, recording-library UX, product billing, or the end-user recording lifecycle. It must not import Ghif code, use Ghif database models, or require Ghif to run. A future product backend may call VoxPipe through a stable provider-neutral execution API/adapter.


## Audio Intelligence capability roadmap

The current capability architecture and M0–M9 delivery plan are maintained in [Audio Intelligence capability architecture](architecture/audio-intelligence-capability-architecture.md), with milestone tracking in [the executable roadmap](ROADMAP.md). This is an additive capability expansion over the completed ingestion, speech, structured-extraction, retrieval and runtime foundations above; it does not reopen their completed acceptance evidence.

- M0 architecture and executable-backlog baseline: complete through [Issue #599](https://github.com/mojtaba-arvin/voxpipe/issues/599) / [PR #624](https://github.com/mojtaba-arvin/voxpipe/pull/624), merged as `5bc34408cc7c1267bfaefcb4f8f53a522a7017e9`.
- M1 structured extraction: [Issue #594](https://github.com/mojtaba-arvin/voxpipe/issues/594) / [PR #596](https://github.com/mojtaba-arvin/voxpipe/pull/596), complete.
- M2 evidence resolution and bounded source navigation: [#621](https://github.com/mojtaba-arvin/voxpipe/issues/621) is complete; resolver [PR #632](https://github.com/mojtaba-arvin/voxpipe/pull/632) and bounded excerpt delivery [PR #623](https://github.com/mojtaba-arvin/voxpipe/pull/623) are merged and validated on `main` (Validate run [51439578679](https://github.com/mojtaba-arvin/voxpipe/actions/runs/51439578679), Runtime Integration run [51439578777](https://github.com/mojtaba-arvin/voxpipe/actions/runs/51439578777)).
- M3–M9 are dependency-ordered in the executable roadmap. Optional human-judged quality research, natural-conversation data acquisition, live hosted inference, production deployment and operator-owned evidence remain separate from repository software completion.

The ownership boundary in [ADR-0049](decisions/ADR-0049-repository-ownership-boundaries.md) remains authoritative: VoxPipe owns its provider-side audio-intelligence engine and contracts, while consumer UI, identity, device and recording-library acceptance remain with their respective repositories.

## Cross-repository ownership and acceptance boundary

VoxPipe owns the audio-intelligence engine and its provider-side contracts, implementation, tests, deployment/runtime and OCI release evidence. GHif owns end-user identity/OTP, application/backend orchestration, tenant/product state and recording-library lifecycle. iOS and Android repositories own their native application code, UI, app lifecycle, Simulator/Emulator tests and physical-device acceptance. The detailed accepted contract is [ADR-0049](decisions/ADR-0049-repository-ownership-boundaries.md).

VoxPipe may verify immutable consumer pins against its public API and processing contracts, but it does not own consumer UI, OTP, Simulator/Emulator, app restart, push-token, human-review or physical-device gates. Consumer E2E results remain mandatory where required by the consumer product; they do not block VoxPipe software completion or OCI release qualification. Downstream failures are attributed to VoxPipe only when exact-source provider-side evidence isolates a VoxPipe defect.

## Public OSS promise and boundaries

- Preserve local/self-hosted operation as a first-class path.
- Keep provider integrations replaceable; paid providers remain opt-in and disabled unless explicitly configured.
- Do not require a live model/API key for ordinary CI, fixture validation, or contributor workflows.
- Keep audio, transcript text, hypotheses, clip IDs, speaker IDs, and private recordings out of public artifacts unless a separately approved data policy explicitly permits them.
- Synthetic fixtures, silver labels, read speech, runtime smoke, and model-load checks must never be described as human-gold or natural-conversation quality.
- No medical/regulated accuracy, universal Persian ASR, or production-readiness claim without the relevant independent evidence.

## Evidence snapshot (2026-12-16; historical measurements retain their original dates)

- Trusted full-archive Common Voice Persian 27.0 run [#46998678744](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46998678744) succeeded on the synchronized PR #248 head `5092676595317c623752500df873a9417626c08d`; aggregate artifact ID `15672694080` contains only four JSON files.
- Independent SpeechBrain LID accepted 50/50 selected clips; Qwen3-ASR produced 50/50 non-empty hypotheses. The bounded model-filtered scripted-read-speech baseline is WER `0.740741` and CER `0.341772`. These high error rates are diagnostic execution evidence, not a quality pass, representative population estimate, human-gold score, or production-quality claim.
- WhisperX processed the exact same 50 audio/hypothesis pairs bound by manifest SHA-256 `340b9642163f1c54b59a22d2e11ffbfcbfaf0606d3f95956e8fd3650aca9040f`: 50/50 clips and 334/334 words aligned, with zero failed clips, missing timestamps, or timestamp-validation failures. Read-speech diarization remains `not_evaluated_read_speech` with no speaker segments.
- PR [#248](https://github.com/mojtaba-arvin/voxpipe/pull/248) is merged to main as `f24fd318b543a913e0e79525d2b7ee3feb3a5a94`. Issues #176/#177/#178/#180/#181/#236 are closed; the M1 execution gate is complete.
- The dedicated human-gold read-speech pilot (#279/#302) was explicitly closed as not planned. Human annotation is not a VoxPipe delivery requirement; no human-gold accuracy claim is made.
- Local tenant-scoped erasure #304 is complete. PR #322 merged as `98e3aeb4c0e1407692696c4f0c03dfb4a64eb60b`, adding separate provider/backup/legal-hold state reporting. Issue #312 is closed after the provider capability inventory and truthful provider-erasure status contract were completed. This does not claim provider-side deletion or backup expiry; production backup and recovery evidence remains separately tracked in #327/#339/#362.
- OCI security remediation VP-0079 / #326 is complete. Protected-main preflight [#48788982784](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48788982784) verified all eight API/worker/PostgreSQL/BusyBox × amd64/arm64 reports with correct platform metadata and zero fixable HIGH/CRITICAL findings. Protected `v0.1.3` publication completed in Publisher recovery [#48948133524](https://github.com/mojtaba-arvin/voxpipe/actions/runs/48948133524); release [v0.1.3](https://github.com/mojtaba-arvin/voxpipe/releases/tag/v0.1.3) includes the OCI manifest, CycloneDX SBOMs, checksums and binary artifacts. Issues #286 and #326 are closed.
- PR [#432](https://github.com/mojtaba-arvin/voxpipe/pull/432) merged as `a3ea9e62abc63afea793f715c10ad996eeb958e1`. Exact-head repository validation [#49054742654](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49054742654) and runtime integration [#49054742600](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49054742600) passed on `6fe72e6281d4b04a5971536ab3dcad511e0def2a`; synthetic restore verified tenant-scoped erasure replay, independent media-object deletion, provider-retention preservation and forced RLS. This is repository CI evidence only; it does not prove production expiry, off-host recovery, Object Lock, recovery-key escrow or RPO/RTO. Issue #431 is closed; parent #327 remains open for production evidence. At that historical post-merge checkpoint, the live branch inventory contained only protected `main`; later branch inventories and the final cleanup are recorded below.
- VP-0080 / [Issue #429](https://github.com/mojtaba-arvin/voxpipe/issues/429) completed on 2026-12-13. Main benchmark run [#49111327250](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49111327250) passed on `b6c47f2a3b32dc957eb54c85bc5ed6199cb25faa`; aggregate-only artifact `16678830167` (SHA-256 `4855486521778aac9dbc3447233200ceeb3feff01ca03eaf40a9169d357ebe03`) verifies 2,149/2,149 test rows / 30 speakers, 1,886 validation rows / 26 speakers, zero validation/test speaker overlap, four pinned test-shard SHA-256 values and split fingerprint `028f379ceb31ae11004d3fd6ffb3e6f93d3f938cbac55f4dcbd69753da880629`. Faster-Whisper Small CPU/INT8 completed all samples with zero failures/rejections; normalized WER/CER 61.22%/20.11%, raw WER/CER 71.65%/22.25%, RTF 0.3361, p50/p95 latency 2.045s/3.112s. This is public read-speech benchmark evidence only; no human-gold, natural-conversation or production-quality claim is made.
- Issue [#437](https://github.com/mojtaba-arvin/voxpipe/issues/437) / PR [#438](https://github.com/mojtaba-arvin/voxpipe/pull/438) reconciled the README and Product Direction delivery snapshot; PR #438 merged to protected `main` on 2026-12-13 as `826f593b537f8a990f4fed6433c14f98e394e008`. Post-merge main run [#49137144843](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49137144843) completed successfully on that exact SHA. All relevant repository checks passed, including Python/PostgreSQL, Go/PostgreSQL, OpenTelemetry runtime and Collector/Prometheus, workflow lint, PostgreSQL backup/restore and pgBackRest PITR. The 2026-12-13 inventory snapshot contained only protected `main`, with no open pull requests at that point; the later 2026-12-16 inventory is recorded below. These CI results do not prove production object expiry, off-host recovery, immutability, recovery-key escrow or representative RPO/RTO.
- PR [#441](https://github.com/mojtaba-arvin/voxpipe/pull/441) merged to protected `main` on 2026-12-13 as `ac46ad2b603db489fd206321ec2c540a200f0c79`; it makes the scheduled GitHub Actions artifact-expiry audit fail closed when an artifact remains listed without GitHub's explicit expired state, rather than treating an elapsed timestamp as proof. Exact merge-SHA Validate run [#49140031503](https://github.com/mojtaba-arvin/voxpipe/actions/runs/49140031503) passed the selected Python/PostgreSQL, Go/PostgreSQL, OpenTelemetry, workflow-lint and PostgreSQL backup/PITR checks. This is repository CI evidence only; no matured scheduled artifact-expiry observation or production S3 retention/replication/immutability/recovery evidence is claimed. The 2026-12-13 snapshot contained only protected `main`, with no open PRs at that point; this historical statement is superseded by the 2026-12-16 inventory below.
- VP-0083 compiler reliability follow-ups are merged. The current delivery snapshot is based on protected VoxPipe main `ecbd57b7facc2a7249e8ab613c44d72021897cb6`. Protected-main Validate [#50292713561](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50292713561) and PR #533 exact-head Validate [#50322640225](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50322640225) plus Runtime integration [#50322640141](https://github.com/mojtaba-arvin/voxpipe/actions/runs/50322640141) passed. A fresh live inventory on 2026-12-18 confirms that protected `main` is the only branch and there are no open VoxPipe pull requests. The accidental no-change ref cleanup request [Gateway #8861](https://github.com/mojtaba-arvin/github-agent-gateway/issues/8861) is closed and the ref is absent; the nine historical refs remain absent after the individually verified GH-005 cleanup recorded in Gateway Issue #7696 and results #7698, #7699, #7700 and #7702–#7707. The work ledger remains at 83 items: 76 done, 6 cancelled/not planned, and VP-0083 in review. The active downstream consumer is iOS PR [#292](https://github.com/mojtaba-arvin/ios-sim-call-recorder/pull/292), currently at head `2959f9b0de4a177e017dde5fadb0468a0b571538` (iOS issue #248); its documented VoxPipe source pin is `140be68e2150ebef95d5a90f882c691bd0b8619b`, a runtime-equivalent ancestor of current documentation-only main. On exact iOS PR #292 head `2959f9b0de4a177e017dde5fadb0468a0b571538`, Release Preflight [#50362588074](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50362588074) failed in the Swift package test job; GHif product E2E [#50362588084](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50362588084) failed while creating a disposable GHif OTP challenge; Bootstrap adoption [#50362588141](https://github.com/mojtaba-arvin/ios-sim-call-recorder/actions/runs/50362588141) passed. The E2E did not reach native product acceptance. Native Simulator, OTP, upload, transcript, restart and sanitized-evidence acceptance therefore remain unproven. Do not weaken commit-identity or product acceptance policy. Production backup/erasure consistency (#327), object-storage retention/expiry (#339), representative-volume RPO/RTO (#361), and off-host PITR/immutability/key recovery (#362) remain deployment/operator evidence gates; disposable CI is not production evidence. The current downstream product acceptance gate remains open; compiler remediation is not the same as native iOS product acceptance.

## Delivery roadmap

### V0 — Legacy M1 automated evaluation (complete)

The historical quality-evaluation workstream's M1 path is complete; its M1 label is distinct from the current Audio Intelligence M1 structured-extraction milestone. PR #248 merged the independent Persian LID, Qwen3-ASR and same-manifest WhisperX workflow after trusted exact-head run #46998678744 succeeded. The run accepted 50/50 clips, generated 50 hypotheses and aligned all 50 exact same pairs (334/334 words, no timestamp failures). It uploaded aggregate/provenance JSON only and removed temporary audio/text/intermediates.

The measured WER 0.740741 and CER 0.341772 are high and remain diagnostic; they are not a quality threshold pass, representative sample, human-gold score or product-quality claim. Common Voice is scripted read-speech, and diarization remains unevaluated. Issues #176/#177/#178/#180/#181/#236 are closed.

### V1 — Non-gating quality follow-ups

- Preserve the current Qwen WER/CER and alignment coverage as immutable operational baselines; any model/scorer changes require controlled comparisons and explicit data rights.
- Human-gold Common Voice annotation pilot #279/#302 is not planned and is not required for VoxPipe delivery. Do not revive it as a release blocker or claim human-gold accuracy.
- Natural-conversation/overlap, code-switch/noisy-field LID, extraction gold quality and human-judged retrieval relevance remain optional quality-program work. Such claims require suitable consented data and independent judgments; synthetic and read-speech fixtures are not substitutes.
- Keep quality investigations separate from repository implementation completion; aggregate edit counters alone do not prove causal acoustic or linguistic root cause.

**Exit:** these are non-gating product-quality programs, not blockers to repository milestones or OCI release implementation.

### V2 — Improve independent OSS capabilities

Prioritize provider-neutral, reusable modules only when tied to an explicit work item and acceptance evidence: diarization on suitable human-reviewed data, extraction gold evaluation, retrieval relevance judgments, robust language identification/code-switch abstention, and documented self-hosted deployment.

- **Optional user-owned local ASR evaluation:** allow self-hosted users to run a local ASR model against audio and references they are authorized to use, reusing the existing corpus manifest, local provider boundary, and WER/CER scorer. Keep file mappings private/local, provider egress disabled by default, and reports explicit that user-provided references are not human gold by default. This is tracked by [#378](https://github.com/mojtaba-arvin/voxpipe/issues/378) / VP-0078 and is not a repository milestone or OCI release gate.

Do not prioritize a Rust rewrite or Ghif-specific integration before measured evidence shows a real need.

### V3 — Release and external integration

- Version the engine/API and publish self-hosting/deployment guidance.
- Provide a stable provider-neutral execution adapter for external orchestrators. The repository contract is documented in [External Orchestrator Execution Contract](architecture/external-orchestrator-execution.md), maps to the existing authenticated Consumer API, and is checked against OpenAPI by repository tests (PRs #456 and #457). It adds no second queue, provider-specific controls, webhook, or stable-v1 claim. A concrete adapter remains gated on selection of a supported target/runtime and authorization model.
- Add contract/conformance tests in this repo; keep product account/device/recording lifecycle outside VoxPipe.
- A future Remote Vault contract concerns file lifecycle and is separate from VoxPipe's speech-processing API.

## Issue ownership

| Issue | Ownership | Current action |
|---|---|---|
| #176/#177/#178/#180/#181/#236 | M1 Persian ASR and alignment | Closed after exact-head full-archive run #46998678744 and merged PR #248 |
| #279/#302 | Human-gold read-speech pilot | Closed as not planned; not a VoxPipe delivery requirement |
| #282 | Divergent branch reconciliation | Closed; historical disposition record. Current post-PR #438 inventory (2026-12-13) contains only protected `main`; no open PRs |
| #286 | OCI distribution | Closed after protected `v0.1.3` publication, registry digest read-back, digest-based Compose smoke, SBOM and provenance verification |
| #304 | Tenant-scoped local erasure | Complete; PR #318 merged and local deletion verified |
| #312 | Provider erasure capability inventory | Closed; provider capability/status contract is complete. No provider deletion or backup-expiry guarantee is claimed; see #327/#339/#362 for operational evidence gates |
| #327 | Cross-class backup/erasure consistency | Repository synthetic restore/erasure slice merged in PR #432; remains open only for production object-storage expiry and off-host recovery evidence. Keep backup disposition unknown/retained_by_policy |
| #429 | Full Neyshekar V6.0 ASR test split / VP-0080 | Closed completed after main run #49111327250 and exact-head CI; 2,149/2,149 test rows, aggregate-only artifact, pinned dataset/model revisions and reproducible local CPU metrics recorded in the roadmap and work ledger |
| #437 / #438 | Current delivery snapshot reconciliation | Closed / merged; README and Product Direction updated; post-merge main CI #49137144843 passed on `826f593b537f8a990f4fed6433c14f98e394e008` |
| #431 | Synthetic cross-class restore/erasure consistency | Closed by PR #432 after exact-head repository and runtime integration checks passed; no production guarantee inferred |
| #339 | Object-storage backup and expiry | Open; disposable Silo coverage is complete, but production replication, immutability, key recovery and actual expiry require target-operator evidence |
| #361 | pgBackRest scheduling and health | Repository scheduler/health implementation is complete; deferred for owner-approved off-host setup and representative-volume RPO/RTO drills |
| #362 | Off-host pgBackRest S3 recovery | Repository-side encrypted PITR against a disposable, versioned Silo bucket over TLS is CI-verified in PR #444 / VP-0082; remains deferred for an operator-approved production target, immutability, recovery-key custody, provider expiry, and representative RPO/RTO evidence |
| #416 | Documentation reconciliation | Historical documentation pass; superseded by current status reconciliation in #437 / PR #438 and follow-up #439 |

## Branch and change policy

- Keep `main` protected and merge via PR.
- Legacy evaluation M1 implementation PR #248 is merged; do not describe it as Draft or keep its exact-head evidence gate open.
- PR #295/#309 (OCI) and #322 (retention contract) are merged.
- Issue #282 records historical divergent-branch reconciliation; it is not a live branch inventory. The live 2026-12-17 inventory contains nine non-default refs, no open PRs, and nine terminal cleanup candidates whose useful changes are represented by merged PRs #493, #498 and #510. Exact refs, SHAs, path/blob proofs and workflow outcomes are recorded in Issues #490/#496 and PR #510. User authorization covers deletion only after verifying that useful content is integrated; use Gateway GH-005 and preserve its exact-SHA and preflight checks. The non-atomic SHA-preflight/delete race-window acknowledgement remains outstanding. Never force-push, reset or rebase shared refs.
- CI is evidence only for the checks and commit it actually ran. The Common Voice full-data result is tied to exact head `5092676595317c623752500df873a9417626c08d`; do not generalize it to natural conversation or human-gold quality.
- No provider-side deletion, backup expiry or legal-hold success is implied by local erasure or retention-state reporting.

## Explicitly deferred / out of scope

- Ghif-specific SDK, user identity, mobile account/session, recording-library and storage lifecycle.
- Paid live inference or provider execution as a required CI path.
- Rust rewrite absent measured performance/maintenance justification.
- Natural-conversation/diarization quality claims without consented natural speech and independent annotation.
- Speech-to-Action and downstream product workflows until speech/extraction/retrieval quality gates exist.


## Historical consumer acceptance snapshots

The dated downstream iOS test observations recorded in earlier revisions of this document are retained as historical evidence only. They do not define current VoxPipe completion or release gates. Under [ADR-0049](decisions/ADR-0049-repository-ownership-boundaries.md), iOS PR #315 and independent review #313 are owned by the iOS repository; GHif OTP/backend investigation #433 is owned by GHif. VoxPipe validates its own pinned provider image/API/runtime contract and attributes failures only when provider-side evidence identifies a VoxPipe defect.

The current state of those consumer workflows must be read from their owning repositories. Their pending or failed state does not reopen VP-0083 or VoxPipe #544.


## Current M8/M9 delivery status — 2026-12-26

- **M8 complete:** [PR #665](https://github.com/mojtaba-arvin/voxpipe/pull/665) merged as 38a97ac40c288c41a09dbb2af89d0e9ff499dfc3. Exact-head Validate/Runtime and post-merge main Validate/Runtime passed; Issues #606, #618 and #619 are closed. Streaming benchmarks use synthetic fixtures and do not claim deployment SLOs.
- **M9 complete:** [PR #666](https://github.com/mojtaba-arvin/voxpipe/pull/666) merged as 4b8619cbb9241d6f2ecc7a002cb8e172e89961d5. Post-merge Validate, Runtime Integration, OCI security and encrypted pgBackRest PITR passed. The main-commit aggregate artifact was downloaded and read back: 1,440/1,440 workflows complete, zero failures, Jain fairness 1.0, and 360 completions per stage. Provider delays remain synthetic; no production capacity claim is made. Operator-owned backup, off-host recovery, key custody and deployment SLO evidence remains separate from repository software completion.

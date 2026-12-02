# VoxPipe product direction and delivery plan (2026-12)

**Status:** active OSS audio-intelligence engine. This document is a current decision addendum to [the executable roadmap](ROADMAP.md), not a claim that every planned capability is complete.

## Product role

VoxPipe is an independent, self-hostable audio processing and intelligence engine:

`Audio → speech/transcript → structured extraction → retrieval → evidence-backed outputs`

It owns audio processing, model/provider adapters, evaluation, transcript/segment/speaker data contracts, structured extraction, retrieval, provenance, and its own deployment/runtime boundary.

It does **not** own end-user accounts, mobile device registration, recording-library UX, product billing, or the end-user recording lifecycle. It must not import Ghif code, use Ghif database models, or require Ghif to run. A future product backend may call VoxPipe through a stable provider-neutral execution API/adapter.

## Public OSS promise and boundaries

- Preserve local/self-hosted operation as a first-class path.
- Keep provider integrations replaceable; paid providers remain opt-in and disabled unless explicitly configured.
- Do not require a live model/API key for ordinary CI, fixture validation, or contributor workflows.
- Keep audio, transcript text, hypotheses, clip IDs, speaker IDs, and private recordings out of public artifacts unless a separately approved data policy explicitly permits them.
- Synthetic fixtures, silver labels, read speech, runtime smoke, and model-load checks must never be described as human-gold or natural-conversation quality.
- No medical/regulated accuracy, universal Persian ASR, or production-readiness claim without the relevant independent evidence.

## Current evidence snapshot (2026-12-02)

- The official Common Voice Persian 27.0 CC0 archive was downloaded and checksum/inventory validated in run [#46019633908](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46019633908).
- Stage 2 accepted 50/50 clips through the independent Persian LID gate and produced 50 non-empty Qwen hypotheses in [run #46613956538](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46613956538).
- That bounded, model-filtered read-speech baseline measured WER 0.740741 and CER 0.341772. It is an operational baseline, not a representative sample, human-gold score, or product-quality claim. See [#274](https://github.com/mojtaba-arvin/voxpipe/issues/274).
- The same run did **not** complete WhisperX alignment; an isolated environment dependency defect stopped execution before alignment. The dependency/runtime smoke was fixed, but no real same-manifest 50-clip alignment result is yet accepted.
- [#248](https://github.com/mojtaba-arvin/voxpipe/pull/248) remains Draft on `fix/issue-236-lid-diagnostics-manifest`. [#281](https://github.com/mojtaba-arvin/voxpipe/pull/281) is a main-to-integration synchronization PR, not the implementation merge.
- [#279](https://github.com/mojtaba-arvin/voxpipe/issues/279) tracks a separate human-reviewed read-speech benchmark protocol. The protocol is not annotation evidence; rights/consent, a controlled workspace, two independent annotators and independent adjudication are still required.

## Delivery roadmap

### V0 — Preserve and complete the current M1 evaluation

1. Keep #236 as the single end-to-end execution owner for the exact Qwen → WhisperX manifest.
2. Run exact-head CI after the latest synchronization; do not infer success from stale or skipped jobs.
3. Execute the trusted manual Common Voice workflow on the frozen 50 accepted audio/hypothesis pairs.
4. Require the exact manifest ID/digest to bind Qwen and WhisperX outputs; validate timestamp ordering, bounds, counts and aggregate report schema.
5. Upload aggregate-only evidence and remove temporary audio/text/intermediates.
6. Keep #177 and #178 open as component acceptance trackers until their evidence is linked from #236; do not create competing branches.

**Exit:** same-manifest real-data alignment and aggregate-only report pass on the exact candidate head; protected-main checks pass; implementation merges through the normal PR process.

### V1 — Diagnose quality and establish human-gold evaluation

- Continue #274's privacy-preserving aggregate diagnostics without claiming causal root cause from edit counters alone.
- Continue #279 only after rights/consent and annotation workspace approval.
- Freeze a model-independent sampling frame and test split before evaluating candidate models.
- Require two independent Persian annotators plus an independent adjudicator.
- Publish aggregate metrics and uncertainty; never publish per-clip content or identifiers.

**Exit:** a defensible read-speech quality evaluation with an explicit target population and limitations. It still does not represent spontaneous conversation.

### V2 — Improve independent OSS capabilities

Prioritize provider-neutral, reusable modules only when tied to an explicit work item and acceptance evidence: diarization on suitable human-reviewed data, extraction gold evaluation, retrieval relevance judgments, robust language identification/code-switch abstention, and documented self-hosted deployment.

Do not prioritize a Rust rewrite or Ghif-specific integration before measured evidence shows a real need.

### V3 — Release and external integration

- Version the engine/API and publish self-hosting/deployment guidance.
- Provide a stable provider-neutral execution adapter for external orchestrators.
- Add contract/conformance tests in this repo; keep product account/device/recording lifecycle outside VoxPipe.
- A future Remote Vault contract concerns file lifecycle and is separate from VoxPipe's speech-processing API.

## Issue ownership

| Issue | Ownership | Current action |
|---|---|---|
| #177 | Qwen ASR component | Continue through #236; close only with component evidence |
| #178 | Forced alignment component | Continue through #236; real same-manifest alignment required |
| #236 | Integrated ASR + alignment | Active; keep open and #248 Draft |
| #274 | High WER/CER investigation | Active diagnostics and evaluation design |
| #279 | Human-reviewed benchmark | Protocol exists; rights/annotation execution pending |
| #282 | Divergent branch reconciliation | Preserve and classify unique commits; no blind deletion |

## Branch and change policy

- Keep `main` protected and merge via PR.
- Keep #248 Draft until its exact-head manual evidence gate passes.
- Do not merge #281 as an implementation PR; it only synchronizes main into the integration branch.
- The retained divergent branches have unique commits and are audited in #282. Do not force-push, reset, rebase shared refs, or delete branches until each unique change has a written disposition.
- CI is evidence for the checks it actually runs; skipped manual/model/data jobs remain outstanding.

## Explicitly deferred / out of scope

- Ghif-specific SDK, user identity, mobile account/session, recording-library and storage lifecycle.
- Paid live inference or provider execution as a required CI path.
- Rust rewrite absent measured performance/maintenance justification.
- Natural-conversation/diarization quality claims without consented natural speech and independent annotation.
- Speech-to-Action and downstream product workflows until speech/extraction/retrieval quality gates exist.

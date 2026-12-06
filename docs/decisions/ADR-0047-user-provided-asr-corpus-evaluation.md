# ADR-0047: Private local ASR evaluation on user-provided corpora

- **Status:** Accepted for implementation planning
- **Date:** 2026-12-06
- **Decision owners:** VoxPipe architecture
- **Tracking issue:** [#378](https://github.com/mojtaba-arvin/voxpipe/issues/378)
- **Work item:** VP-0078

## Context

VoxPipe already exposes authenticated, tenant-scoped audio ingestion; durable asset storage and retention; a versioned speech corpus provenance manifest (speech-corpus-manifest.v1); manifest validation; local STT adapters; and a scorer that reports raw and normalized WER/CER plus operational metrics.

The existing pinned FLEURS runner is intentionally a public, reproducible benchmark with a fixed dataset revision, split, source-file checksum, model provenance and attribution. It must not be changed into a general-purpose downloader or lose its exact-source reproducibility.

A user or organization may already possess audio and reference transcripts they are authorized to process. They should be able to run a private, local ASR evaluation without asking VoxPipe maintainers to acquire, publish, or host that corpus. This is a separate workflow from uploading audio for ordinary ingestion/transcription: an evaluation also needs a reference mapping, a declared split and reproducible scoring metadata.

The existing corpus-governance contract is already complete at the repository level. It distinguishes public benchmark licenses from individual consent and separates public benchmark data from customer audio. The project has explicitly decided that a human-gold Persian read-speech pilot (#279/#302) and consented natural-conversation acquisition (#47) are not delivery requirements. This ADR does not reopen those decisions.

## Decision

1. Add an optional local/self-hosted ASR corpus evaluation workflow for users who supply their own authorized audio and reference text.
2. Keep the existing public speech-corpus-manifest.v1 backward compatible. Define the private local resource mapping in a separate versioned contract or another explicitly backward-compatible extension; do not make a local filesystem path part of the public, shareable corpus manifest.
3. Reuse the current manifest validator, local provider/adapter boundary, and benchmark_stt.py scorer. Do not fork the Persian normalization, edit-distance, WER/CER or model execution implementation.
4. Resolve each local resource beneath an explicitly configured corpus root. Reject traversal, symlink escape, duplicate sample IDs, missing resources, inconsistent metadata, unsupported splits/tasks, and audio/reference bytes whose SHA-256 does not match the declared digest.
5. The first supported execution path is local inference. No provider egress is enabled by default. Hosted inference is a separate opt-in design requiring explicit data-egress, privacy, credential and spend approval.
6. Keep audio, reference transcripts, per-item hypotheses and detailed errors in a user-selected private local output directory with restrictive permissions. Default public artifacts and logs contain only approved aggregate metrics and content-free provenance; never publish raw or derived customer content.
7. Record the exact corpus and resource hashes, license/attribution, consent basis, split, manifest/contract version, model/provider identifier and revision, inference configuration, normalization version, runtime environment and aggregate metrics.
8. Treat user-supplied reference text as a user-provided reference, not independently adjudicated human gold. Reports must state that WER/CER applies only to the declared corpus/split and does not establish representativeness, natural-conversation performance, diarization quality, VAD quality, medical readiness, or production accuracy.
9. Keep the workflow optional and non-gating for repository milestones, OCI publication, and the project's existing M1 delivery claims. CI uses only tiny synthetic fixtures and never downloads user audio or publishes private transcripts.

## Alternatives considered

### Reuse the existing FLEURS runner by making its dataset configurable

Rejected as the primary design. The current runner intentionally pins one public dataset revision and split. Generalizing it in place risks weakening the reproducibility and provenance guarantees of an existing benchmark. A separate local runner can reuse its provider/scoring building blocks without changing the public benchmark contract.

### Treat the ingestion API alone as BYOD evaluation

Rejected as incomplete. Ingestion stores/validates an audio asset and creates processing work, but it does not express a ground-truth reference, evaluation split, scorer configuration, or evaluation report lifecycle.

### Extend the public corpus manifest with local paths

Rejected because local filesystem paths are host-specific and may disclose private directory structure. A public provenance manifest should remain portable and shareable; local path resolution belongs in a private local resource map.

### Require a human-gold corpus before enabling custom evaluation

Rejected. The user may run a clearly labelled diagnostic against references they supply. The product must not overstate the result as human-gold or use it to close a human-annotation/evidence gate.

### Build a hosted dataset workspace or remote evaluation service

Deferred. A local workflow meets the initial user need without a new account plane, data service, storage dependency, public corpus or vendor egress. Consider a remote workspace only after a concrete multi-user product requirement and separate privacy architecture review.

## Security and privacy constraints

- The user must have authority to process the audio and reference data under the declared license, consent and purpose.
- Keep the corpus private by default. No automatic upload to GitHub, CI, public object storage, telemetry, support bundles or hosted inference.
- Treat audio, transcripts, filenames and metadata as untrusted input. Bound file count, file size, duration, parser time and resource consumption.
- Resolve paths under one configured root and reject symlink/path traversal escapes before decoding.
- Do not emit transcript text, audio bytes, direct identifiers, raw provider errors, or private absolute paths in logs/reports.
- Preserve the existing ingestion tenant isolation and retention/erasure behavior; the new local evaluation workflow must not create an alternate path around it.
- A public dataset license is not automatically proof of individual recording consent. Preserve the manifest's explicit consent-basis distinction.

## Consequences

- Users with their own lawful audio/reference data can evaluate a local ASR provider without waiting for a maintainer-provided corpus.
- The pinned public FLEURS benchmark remains independently reproducible and unchanged.
- The project adds a distinct evaluation input mapping and CLI, but no centralized dataset registry, hosted corpus service, or new mandatory storage engine.
- Custom evaluation results become traceable to exact data, model, configuration and normalization versions.
- The result is a diagnostic for the supplied data; independent annotation and representative corpus evidence remain separate quality-program requirements.

## Revisit when

Reconsider hosted evaluation, shared corpus catalogs, or additional modalities only when a concrete multi-user requirement, data-egress model, ownership/retention policy, and operational acceptance plan exist. Do not reopen #47, #279, or #302 merely because this optional local evaluation capability is implemented.

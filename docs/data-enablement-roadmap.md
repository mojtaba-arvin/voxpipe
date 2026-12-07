# VoxPipe Data Enablement Adoption Roadmap

**Decision:** Support private, local evaluation of user-authorized audio corpora by reusing the existing ingestion, corpus-manifest, governance, and scoring components.

## Architecture decisions

- Reuse tenant-scoped batch ingestion, `speech-corpus-manifest.v1`, corpus governance, and the existing WER/CER scorer. Keep the pinned FLEURS benchmark protocol unchanged.
- Keep user corpora, public benchmark corpora, human-gold annotations, and natural-conversation evidence as distinct data/evidence lanes.
- Local inference is the first BYOD path. Network/provider egress is disabled by default; any hosted provider requires explicit data-egress and spend opt-in.
- Raw audio, reference transcripts, and per-item hypotheses remain private. Do not place them in GitHub, CI artifacts, telemetry, or public reports.
- Bind results to corpus revision, resource hashes, split, model/provider revision, normalization version, runtime settings, and scoring protocol.
- User-supplied reference text is not human-gold without independent annotation/adjudication evidence.
- BYOD does not establish natural-conversation, overlap, diarization, VAD, medical, or production quality.

## Ordered roadmap

1. **Architecture record:** this document and [Issue #380](https://github.com/mojtaba-arvin/voxpipe/issues/380) record the local corpus boundary.
2. **Local evaluation:** implement [Issue #378](https://github.com/mojtaba-arvin/voxpipe/issues/378), preserving manifest v1 compatibility and using a separate versioned local resource mapping.
3. **Security and reproducibility:** verify path confinement, symlink rejection, SHA-256 integrity, deterministic evaluation, no network egress by default, and private raw-data handling.
4. **Evidence lanes:** preserve the pinned FLEURS baseline. Do not reopen previously closed/not-planned human-gold or natural-conversation work, and do not infer broader claims from user-corpus evaluation.

## Acceptance boundary

A self-hosted user can evaluate an authorized local corpus and receive reproducible, provenance-bound metrics without a maintainer-hosted dataset. This does not change benchmark baselines or establish human-gold or natural-speech quality.

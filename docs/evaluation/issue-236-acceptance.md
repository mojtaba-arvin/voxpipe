# Issue #236 — aggregate report and acceptance audit

Audit snapshot: 2026-11-28  
Repository: `mojtaba-arvin/voxpipe`  
Audited implementation head: `c1bd55adca697fe75505ab6917315097961b521e` (Draft PR #230)  
Main base: `3e7f99060991713eeea83cdd52b8abcfe934f09f`

This document is an evidence ledger, not an acceptance declaration. It deliberately does not change PR #230, PR #212, PR #229, or the ASR/alignment implementation branches.

## Severity-ranked findings

### P0 — No successful 50-clip ASR or alignment evidence

The exact-head full evaluation, Actions run [#46147188648](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147188648), failed in the Qwen job during independent language identification. The trace ends in `src/voxpipe/speech/language_id.py` with:

```
ValueError: language identification requires at least one second of finite normalized audio
```

The archive download and SHA-256 validation succeeded in that run. The cleanup steps succeeded. WhisperX was skipped because Qwen exited non-zero. The ASR artifact was only 975 bytes and the workflow log says one file was uploaded; it did not contain Qwen or alignment reports. Therefore there are no valid Common Voice WER/CER values, no real alignment coverage, and no evidence that 50 hypotheses were produced.

The duration pre-filter uses FFprobe and a >=1 second threshold, but that did not guarantee the decoded/resampled waveform passed the LID model's finite-normalized-audio duration check. The failing clip must be handled as a per-clip rejection/failure or the selection predicate must be made consistent with the exact waveform passed to LID. Do not silently replace it after the 50 are frozen.

### P1 — Aggregate report does not bind alignment to the ASR sample set

The workflow currently passes the Qwen-generated `$RUNNER_TEMP/voxpipe-qwen-alignment-input/alignment_input.jsonl` directly to WhisperX, which is the correct same-run handoff. However, the two aggregate reports do not carry a shared opaque sample-set identifier or manifest digest, and `eval/issue47/aggregate_speech.py` does not compare `alignment_report.clip_count` with `qwen_report.sample_count`.

A future report could therefore pass the current aggregate checks with two different 50-clip sets. Add a non-content-bearing, per-run manifest binding (for example, a random run-scoped token written into the temporary manifest and echoed by both reports) and require equality in the aggregate validator. Do not publish clip IDs, speaker IDs, paths, references, or hypotheses.

### P1 — Group C aggregate drops required ASR failure counts

`eval/issue47/qwen3_asr_persian.schema.json` records requested/selected/rejected counts, duration shortfall/probe failures, language-ID failure buckets, and transcription failure buckets. But `eval/issue47/aggregate_speech.py` currently copies only `sample_count`, WER and CER into `read_speech.metrics`; it omits the selected/rejected/failed breakdown from the Group C aggregate.

The aggregate contract should expose, at minimum: requested count, selected count, duration shortfall, duration rejects, duration-probe failures, accepted ASR count, rejected count, language-ID failures by category, empty/failed transcription count, aligned count, and alignment failures. Preserve the underlying ASR report as an artifact when it exists.

### P1 — Alignment runtime provenance is incomplete

The Qwen report records Python, Torch, Transformers, SpeechBrain, TorchAudio and Hugging Face Hub versions. The alignment report schema records WhisperX, device, model dtype, sample rate and batch size, but does not require Python, Torch or TorchAudio versions. The workflow creates `$RUNNER_TEMP/align-installed.txt` and audits the installed environment, but that freeze is temporary and is not included in the aggregate report.

Record the actual alignment runtime versions in `alignment_cv.json` and carry them into Group C. Keep the immutable aligner model revision `234714078a1398a9db88194c5a40fefe6f376dc1`, CPU, actual dtype and batch size.

### P1 — Stale LID-threshold warning contradicts the calibrated configuration

At the audited head, `eval/issue47/qwen_transcription.py` sets `LID_CONFIDENCE_THRESHOLD = 0.5` and records the passed threshold in the report. However, the generated warning text still says the confidence threshold is `0.0` and applies no additional floor. This is stale and contradicts the calibration provenance and PR description. Generate the warning from the actual configured threshold or remove the contradictory warning. Do not claim that FLEURS guarantees Common Voice accuracy.

### P2 — Failure-safe WER/CER contract is sound, but exceptional failure is under-reported

The Qwen report builder sets WER, CER, word errors, character errors and reference totals to null when metrics are absent. Its schema also requires null WER/CER for `status: failed`. The Group C aggregator only constructs read-speech metrics after validating a passed Qwen report and completed alignment report; on a failed job or rejected evidence, `read_speech.metrics` remains null. This prevents a failed ASR run from becoming non-null WER/CER through the aggregate path.

The weakness is observability: an uncaught per-clip LID exception exits before the Qwen report is written. The workflow then has only archive provenance, not a structured failed Qwen report with selected/rejected/failure counts. Ensure every handled evaluation failure produces a schema-valid failed report with null WER/CER, while retaining a non-zero job result.

### P2 — Privacy and cleanup paths are appropriately bounded in the inspected workflow

Inspected paths:

- `.github/workflows/common-voice-asr.yml`
- `eval/issue47/common_voice_archive.py`
- `eval/issue47/qwen_transcription.py`
- `eval/issue47/persian_alignment.py`
- `tests/test_common_voice_workflow_privacy.py`

The workflow artifact allowlist contains only:
`common_voice_archive.json`, `qwen3_asr_persian.json`, `alignment_cv.json`, and `speaker_segments.json`.
It does not include the archive, audio, references, hypotheses, alignment JSONL, or installed-package freeze. Qwen uses a temporary directory when no explicit intermediate directory is supplied; the workflow's explicit intermediate directory is removed by the final `if: always()` cleanup. The full archive is removed before WhisperX model loading and the archive directory is removed again in final cleanup. WhisperX uses its own `TemporaryDirectory` for word-level intermediates.

Run #46147188648 confirms both archive-removal and final temporary-directory cleanup steps completed successfully after the Qwen failure. This verifies the observed runner cleanup path for that run; it is not proof against hard runner termination or external artifact retention beyond GitHub's configured artifact lifecycle.

### P2 — Read-speech and diarization boundaries are explicit

The alignment report requires `diarization_status: not_evaluated_read_speech` and `speaker_segment_count: 0`; the speaker artifact writer emits `speaker_segments: []`. The report warnings explicitly distinguish scripted read speech from natural conversation and alignment coverage from gold timestamp accuracy. The aggregate also marks `natural_conversation_evidence: false` and `medical_readiness_claim: false`.

Keep these constraints unchanged. Do not infer human-gold accuracy, conversational ASR, diarization quality, or production readiness from this benchmark.

## Provenance contract — required fields

| Area | Required evidence | Current implementation |
|---|---|---|
| Dataset | MDC dataset ID, Common Voice release/version, locale, task, license, source URL/release date | Present in archive/Qwen reports |
| Archive | Exact archive name, byte size, SHA-256, audio/metadata counts, official SDK version | Present in archive provenance |
| ASR/LID models | Model IDs, immutable revisions, licenses, calibrated threshold and control dataset revision | Present in Qwen report |
| ASR runtime | Python, Torch, Transformers, SpeechBrain, TorchAudio, Hugging Face Hub; CPU/float32; batch size | Present in Qwen report |
| Alignment model | Aligner ID/revision/license; WhisperX version; actual dtype; CPU; batch size | Present |
| Alignment runtime | Python, Torch and TorchAudio versions | Missing from alignment report |
| Sample accounting | Requested, selected, duration rejected/shortfall/probe failures, LID rejected, transcription failed, accepted | Present in Qwen report; not propagated fully to Group C |
| Same-sample proof | Shared run-scoped manifest binding echoed by Qwen and alignment reports and checked by aggregator | Missing |
| Privacy | Explicit false upload flags; aggregate-only artifact allowlist | Present in inspected workflow/reports |
| Diarization | `not_evaluated_read_speech`; empty speaker segments | Present |

Verified official archive identity:

- Dataset ID: `cmu5xazgy00finq074vaqo1b3`
- Version: `cv-corpus-27.0-2026-09-11`
- Locale/license: `fa` / `CC0-1.0`
- Archive size: `11236660956` bytes
- SHA-256: `f71fd362846433376b529d3f2ce4258a4075d9da8fe2b0f4b12465c12672a65d`
- Audio / metadata files: `395173` / `10`

## CI and run evidence

| Run | Purpose | Observed result |
|---|---|---|
| [#46147024740](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147024740) | Exact-head repository validation | All 6 executed jobs passed; Common Voice bounded sample step skipped |
| [#46147024701](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147024701) | Runtime integration | 2/2 jobs passed |
| [#46147024724](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147024724) | Dependency audit | 3/3 jobs passed |
| [#46147024729](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147024729) | Silver evaluation checks | Aggregate checks passed; real Common Voice ASR and Qwen smoke skipped |
| [#46145923356](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46145923356) | FLEURS LID calibration/held-out controls | Job passed; PR #230 reports 400 validation + 400 held-out control results |
| [#46147188648](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147188648) | Full Common Voice + Qwen + WhisperX + Group C | Archive validation passed; Qwen failed in LID; alignment skipped; Group C aggregate generated failure outcome; cleanup succeeded |

The repository-validation and dependency checks are useful but do not substitute for the failed real-data run.

## Evidence-based acceptance checklist

- [x] Official full archive downloaded from MDC; exact identity, release and SHA-256 verified.
- [x] No mirror/alternate archive path introduced.
- [x] LID calibrated with disjoint FLEURS validation and held-out controls; threshold is 0.5 in code.
- [x] Offline timestamp validation covers non-finite, boolean, negative, reversed, out-of-range, ordering and overlap cases.
- [x] ASR failure path does not yield non-null WER/CER in the aggregate contract.
- [x] Workflow artifact allowlist excludes audio, transcript text, hypotheses, per-word alignment JSONL and package freeze.
- [x] Inspected run completed archive and intermediate cleanup steps.
- [x] Read-speech diarization is explicitly not evaluated and speaker segments are empty.
- [ ] Fix the duration-probe / decoded-waveform LID mismatch so a selected clip cannot abort the entire run without a structured failure report.
- [ ] Produce a schema-valid failed Qwen report for handled/exceptional evaluation failure, with all counts and null WER/CER.
- [ ] Run exactly 50 frozen Common Voice clips through LID and Qwen; all must pass and produce non-empty hypotheses.
- [ ] Bind Qwen and alignment reports to the same exact manifest with a non-content-bearing run-scoped identifier.
- [ ] Run WhisperX on those exact 50 pairs; report 50 clips and actual alignment/timestamp counts.
- [ ] Add Python/Torch/TorchAudio alignment runtime versions to the alignment report.
- [ ] Propagate selected/rejected/failed counts into the Group C aggregate.
- [ ] Remove the stale 0.0-threshold warning.
- [ ] Inspect the final uploaded artifacts and verify only aggregate/provenance files are present.
- [ ] Verify exact-head CI and full end-to-end run after the fixes.
- [ ] Update #177 and #178 from the actual run evidence; do not close either on smoke/model-load evidence.

## Ownership boundary

PR #212 owns the WhisperX aligner implementation. PR #229 owns timestamp invariants. PR #230 owns the independent LID/Qwen runtime and current workflow handoff. This audit identifies report/provenance/integration gaps; it does not duplicate those implementations or authorize changes to those branches.

Issue #236 remains open until every unchecked acceptance item is backed by exact-run evidence.

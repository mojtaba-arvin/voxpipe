# Archived pre-M1 acceptance audit — Issue #236

**Archive date:** 2026-12-02  
**Original audit date:** 2026-11-28  
**Original audited head:** `c1bd55adca697fe75505ab6917315097961b521e` (Draft PR #230)  
**Original failed run:** [#46147188648](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46147188648)  
**Current M1 integration:** [PR #248](https://github.com/mojtaba-arvin/voxpipe/pull/248)

> Historical evidence only. This document records the pre-M1 failure and the engineering findings that motivated the current implementation. It is not the current acceptance status and must not override later exact-head evidence.

## Original failed-run observation

The official Common Voice archive download and SHA-256 validation succeeded, but the Qwen job failed during independent language identification with:

```
ValueError: language identification requires at least one second of finite normalized audio
```

WhisperX was skipped because Qwen exited non-zero. The uploaded artifact did not contain Qwen or alignment reports. At that time there were no valid Common Voice WER/CER values, no real alignment coverage, and no evidence that 50 hypotheses were produced. Cleanup steps succeeded.

The failure exposed a mismatch between the FFprobe duration pre-filter and the decoded/resampled waveform passed to the LID model. The acceptance rule was to reject/report a bad clip rather than silently replace it after the 50-clip sample had been frozen.

## Original report-contract findings

The audit identified these gaps:

1. **Same-sample proof:** Qwen and alignment reports did not yet carry a shared run-scoped manifest identity and digest checked by Group C.
2. **Failure accounting:** Group C did not propagate selected/rejected/duration/LID/transcription failure counts.
3. **Alignment runtime provenance:** Python, Torch and TorchAudio versions were missing from the alignment report.
4. **Stale threshold warning:** a warning claimed a 0.0 LID threshold despite a 0.5 configured floor.
5. **Failure observability:** exceptional LID failure could exit before a structured failed Qwen report was written.

The audit also verified the then-current artifact allowlist excluded audio, reference text, hypotheses, per-word alignment JSONL and package freezes; archive and intermediate cleanup succeeded; diarization was explicitly marked `not_evaluated_read_speech`.

## Historical acceptance checklist

At the original audit, these remained unproven:
- exactly 50 frozen Common Voice clips passing independent LID and producing non-empty Qwen hypotheses;
- WhisperX alignment over those exact same 50 pairs;
- a shared manifest identity/digest validated by Group C;
- complete alignment runtime provenance and failure-count propagation;
- a successful exact-head full run and aggregate-only artifact inspection.

## Superseding evidence

Manual full-archive run [#46841551923](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46841551923) later succeeded on implementation head `4e28bdb5ce2db3b64adecd8fdfd5234debb023c0`. The aggregate-only artifact was inspected and confirmed:
- independent LID accepted 50/50;
- Qwen produced 50/50 non-empty hypotheses;
- WhisperX aligned the same 50 clips and same manifest ID/digest;
- 334/334 words aligned, zero unaligned words, and zero timestamp validation failures;
- no audio, source transcripts, hypotheses, per-word intermediates or speaker IDs were uploaded.

The run's Qwen WER/CER remain high (0.740741 / 0.341772); this is model-filtered scripted read-speech, not human-gold accuracy or production-quality evidence. Read-speech diarization remains unevaluated.

PR #248 was subsequently synchronized with current main by PR #293 (normal merge commit `70445dc2ac757bf9537eb3be8ac1b46129c8b43b`). A new exact-head rerun and protected-main required checks are still required before M1 integration is complete.

## Provenance

The original detailed audit was retained on branch `audit/issue-236-report-contract`, commit `3a29be574225c00e4b3299ea4469b25982ca8562`. This archive intentionally preserves the key historical findings and supersession link without treating the old failed run as current acceptance evidence.

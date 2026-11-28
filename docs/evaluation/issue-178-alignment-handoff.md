# Issue #178 — exact-sample alignment handoff

## Status and evidence boundary

This document defines the handoff from Issue #177 to the already implemented
WhisperX CTC aligner. It does not start or duplicate an ASR pipeline.

The aligner runtime is pinned to WhisperX 3.8.6 and
`jonatasgrosman/wav2vec2-large-xlsr-53-persian` revision
`234714078a1398a9db88194c5a40fefe6f376dc1` (Apache-2.0). The verified
runtime is CPU, float32 model weights, batch size 1. The model-load smoke is
not audio-alignment evidence.

## Exact 50-pair contract

The only accepted input is the job-local manifest emitted by the successful
Issue #177 run after all 50 selected clips have independently passed the
Persian language gate and produced non-empty hypotheses.

- Consume the exact manifest from #177; do not select, reorder, replace,
  normalize, regenerate, or transcribe clips in this job.
- Require exactly 50 unique selected clip identities and exactly 50 manifest
  rows. Preserve the mapping from each selected audio path to its Qwen
  hypothesis. A failure among the 50 is a failed evaluation, not permission
  to substitute another clip.
- The current aligner CLI manifest shape is JSONL with `audio_path` and
  `transcript`. The latter must be the exact Qwen hypothesis, not the
  Common Voice reference transcript.
- Validate the manifest's clip identity/order against the ASR run's temporary
  selection manifest before alignment. Do not persist that identity map in an
  artifact.
- Run the existing isolated CPU WhisperX environment and pinned model only
  after the complete 50-row prerequisite is satisfied.

## Output validation contract

For each clip, validate the entire alignment response before counting it as
aligned. In addition to finite numeric bounds, booleans, negative values,
reversed intervals, out-of-duration timestamps, monotonic ordering and the
20 ms overlap tolerance, the integration must detect:

- missing word entries relative to the hypothesis token sequence;
- empty or malformed segment/word containers and malformed word records;
- a clip with no usable word timestamps;
- partial word output incorrectly reported as a fully aligned clip.

Report expected words, valid aligned words, missing words, malformed records,
and timestamp-validation failures as aggregate counts only. Do not upload
hypothesis tokens or per-clip/per-word diagnostics. Keep the 20 ms overlap
policy explicit; do not treat read-speech overlap as diarization evidence.

## Temporary-file and artifact boundary

Audio, Common Voice references, Qwen hypotheses, clip identity maps, the
input manifest, extracted audio and per-word alignment JSONL must remain in
job-local temporary storage. The alignment intermediate must be created under
a temporary directory and removed on normal exit and failure. The workflow
cleanup must remove the archive and the complete ASR-to-alignment handoff
directory even when ASR or alignment fails.

The only permitted published outputs are sanitized aggregate ASR/alignment
metrics, model/runtime provenance, archive provenance and
`speaker_segments.json` with
`diarization_status: not_evaluated_read_speech` and an empty
`speaker_segments` list. Never upload audio, transcript/hypothesis text,
per-word JSONL, client IDs or speaker IDs. Artifact path allowlists should be
explicit; do not upload a directory containing temporary inputs.

## Current dependency and next action

Issue #177 is still the hard prerequisite. Run #46147188648 validated and
downloaded the official archive and installed the isolated WhisperX runtime,
but Qwen stopped before transcription because the first selected clip was
shorter than the independent LID gate's one-second minimum. The aligner step
was skipped and the temporary archive/handoff directory was cleaned up.
Therefore there are no valid 50 hypotheses and no real alignment result yet.

Once #177 publishes a successful exact-50 result, dispatch the existing
end-to-end workflow against that same pinned Common Voice release, inspect
the ASR selection/hypothesis manifest and aggregate report, then allow the
existing WhisperX step to consume its exact temporary manifest. Do not run
alignment early or create substitute hypotheses.

## Ownership boundary

PR #230 owns its existing ASR, workflow and shared evaluation files. This
handoff is deliberately documentation-only and does not modify those files
or the merged alignment implementation/tests from PRs #212 and #229.

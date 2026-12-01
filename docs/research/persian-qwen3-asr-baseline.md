# Persian Qwen3-ASR first 50-clip baseline — scoring audit

**Status:** preliminary evidence audit; the root cause of the high error rate is not established.

**Related work:** Issues [#177](https://github.com/mojtaba-arvin/voxpipe/issues/177), [#236](https://github.com/mojtaba-arvin/voxpipe/issues/236), completed execution [#257](https://github.com/mojtaba-arvin/voxpipe/issues/257), and quality investigation [#274](https://github.com/mojtaba-arvin/voxpipe/issues/274).

## Reproducible run

- Workflow: [Evaluation baseline run #46613956538](https://github.com/mojtaba-arvin/voxpipe/actions/runs/46613956538)
- Evaluated branch head: `a96e71b97299e0fd2bfa8549f95cb9973349fc86`
- Dataset: Common Voice Scripted Speech 27.0, Persian (`cv-corpus-27.0-2026-09-11`), CC0-1.0.
- Official archive: 11,236,660,956 bytes; SHA-256 `f71fd362846433376b529d3f2ce4258a4075d9da8fe2b0f4b12465c12672a65d`; 395,173 audio files and 10 metadata files validated.
- ASR model: `Qwen/Qwen3-ASR-0.6B-hf`, revision `40946090cac63fc01d723a83174e16515073d7c0`, Apache-2.0; CPU, float32, batch size 1, deterministic decoding, max 256 new tokens.
- Independent LID: SpeechBrain VoxLingua107 ECAPA revision `0253049ae131d6a4be1c4f0d8b0ff483a0f8c8e9`; confidence floor 0.5; Persian must be the top label before forced-Persian Qwen decoding.

## Aggregate outcome

| Measure | Observed |
|---|---:|
| Candidate rows scanned | 81 / 100 |
| Duration rejects / probe failures | 0 / 0 |
| Independent Persian predictions | 54 |
| Frozen sample / Qwen hypotheses | 50 / 50 |
| LID rejects: Arabic | 2 |
| LID rejects: low confidence | 4 |
| LID rejects: out of inventory | 23 |
| LID classification errors | 2 |
| Qwen empty / unexpected-language / inference failures | 0 / 0 / 0 |
| Reference words | 351 |
| Word edit errors | 260 |
| WER | **0.740741** |
| Reference characters (whitespace excluded) | 1,343 |
| Character edit errors | 459 |
| Whitespace-excluded CER | **0.341772** |
| Audio duration / ASR+LID inference | 424.224 s / 252.629292 s |
| Real-time factor | 0.595509 |

The report status was `passed`: exactly 50 independently Persian-accepted clips were frozen and all 50 produced non-empty hypotheses. This is an execution-contract pass, not an ASR quality pass.

## Scoring implementation audit

The pinned evaluator's `corpus_error_rates` implementation:

1. Applies Unicode NFKC normalization.
2. Maps Arabic Yeh/Alef Maksura/Kaf and Persian/Arabic digits to the evaluator's canonical characters.
3. Replaces punctuation, symbols and combining marks with spaces, then collapses whitespace.
4. Computes per-utterance Levenshtein edit distance over whitespace-separated words; sums those edit counts and divides by total normalized reference words. This is corpus WER: `260 / 351 = 0.740741`.
5. Computes per-utterance Levenshtein edit distance over characters after removing spaces; sums those counts and divides by total normalized reference characters excluding spaces. This is a whitespace-excluded normalized CER: `459 / 1343 = 0.341772`.

The aggregation is mathematically consistent with the implemented corpus-level edit-distance ratios. It is not a raw-text score: punctuation, symbols, combining marks and whitespace differences are intentionally excluded. The CER label should therefore always be read with its whitespace-excluded normalization policy.

The current report schema and tests validate aggregate shape, complete-sample gating, privacy fields, language gating and the metric implementation's unit behavior. They do not independently validate the Common Voice reference quality or the semantic correctness of each hypothesis.

## What this evidence does and does not establish

- The result is a deterministic, model-filtered bounded sample: the first 50 accepted Persian clips among at most 100 metadata candidates. It is not a representative random sample of Persian speech.
- Only 351 reference words contribute to WER (about seven per clip). A small, short-utterance sample can have high variance; this result must not be generalized to all Persian speech.
- The aggregate-only artifact intentionally excludes clip identifiers, audio, references and hypotheses. Consequently, this report cannot show whether errors are concentrated in particular speakers, dialects, acoustic conditions, reference conventions or utterance lengths.
- The score is not human-gold accuracy. No independent human transcript adjudication was performed.
- Common Voice is scripted read-speech, not natural conversation. It says nothing about conversational diarization, overlap, code-switch boundaries or speaker attribution.

No evidence in this audit establishes a metric implementation defect or a single model failure mechanism. The high WER is a real observed aggregate result under the declared normalization and selection policy; its cause remains unresolved.

## Next diagnostic work

1. Preserve this exact run as the baseline; do not overwrite or silently replace it.
2. Add privacy-preserving aggregate diagnostics in a subsequent run: insertion/deletion/substitution totals; WER/CER by reference-length buckets; normalized reference/hypothesis token-count ratios; and aggregate language-confidence bands. Do not retain or upload per-clip identifiers, transcripts, hypotheses or audio.
3. Audit reference normalization against a small, separately governed and human-reviewed sample. If a human-gold quality claim is needed, require two independent Persian annotators and an independent adjudicator for disagreements.
4. Define release-quality thresholds only after the evaluation population, sampling policy and annotation protocol are fixed. Do not derive thresholds from this 50-clip model-filtered sample.
5. Keep natural-conversation claims separate; public availability or a dataset license does not establish individual consent.

## Privacy and evidence boundary

The run uploaded only the sanitized archive provenance and aggregate Qwen report. Audio, reference text, hypotheses, per-clip identifiers and speaker identifiers were not included. Do not add per-clip details to future artifacts or issue comments.

# Persian ASR aggregate error-operation diagnostics

This note describes the aggregate-only diagnostic extension for Issue #274.

The pinned Common Voice 27.0 Persian run is a deterministic, model-filtered bounded sample of scripted read speech. Its WER/CER values are operational baselines only; they are not representative population estimates, human-gold accuracy, conversational performance, or production-quality evidence.

## What the counters mean

The ASR evaluator reconstructs deterministic Levenshtein edit paths in memory and emits only corpus-level counts of word and character insertions, deletions, and substitutions. For each level, the three operation counts sum exactly to the corresponding existing edit-distance total. The WER/CER formulas and normalization are unchanged.

Tie-breaking is deterministic (match, substitution, deletion, insertion). Consequently, operation categories are a reproducible decomposition of edit distance, not unique semantic explanations: ambiguous alignments can admit more than one minimum-cost edit path. The counters cannot identify acoustic, linguistic, decoding, reference, or normalization root causes.

## Privacy boundary

No per-clip IDs, audio, references, hypotheses, edit sequences, or per-example diagnostics are written to the report. The operation counts are accumulated in memory and only corpus totals are serialized. Existing temporary-only audio/hypothesis handling and upload prohibitions remain unchanged.

## Interpretation and next steps

Use the counts to decide whether aggregate errors are predominantly insertions, deletions, or substitutions, then design controlled follow-up experiments. Do not infer the cause from these counters alone. Root-cause claims require additional independently controlled evidence. Any human-gold evaluation requires two independent Persian annotators and independent adjudication; model-generated labels and synthetic fixtures are not substitutes.


## Aggregate stratification

The Qwen report also includes reference-length buckets (1–5, 6–10, 11–20, and 21+ normalized reference words) and independent LID confidence bands (0.50–0.60, 0.60–0.70, 0.70–0.80, 0.80–0.90, and 0.90–1.00). Both are counts over the frozen LID-accepted sample, including when transcription is incomplete; the counters do not include per-clip scores or text. Confidence values outside the finite [0, 1] range are treated as classification failures and cannot enter the sample.

These strata can reveal aggregate associations between reference length, gate confidence and error totals, but they do not prove causation or generalize beyond this bounded model-filtered read-speech sample. The actual counters still require a trusted exact-head Common Voice run.


The new stratification properties are optional in schema version 1 so previously published aggregate-only Qwen reports remain valid. The current evaluator always emits both maps; the report builder validates their fixed keys and count totals before serialization.

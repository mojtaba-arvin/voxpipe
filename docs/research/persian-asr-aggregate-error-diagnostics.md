# Persian ASR aggregate error-operation diagnostics

This note describes the aggregate-only diagnostic extension for Issue #274.

The pinned Common Voice 27.0 Persian run is a deterministic, model-filtered bounded sample of scripted read speech. Its WER/CER values are operational baselines only; they are not representative population estimates, human-gold accuracy, conversational performance, or production-quality evidence.

## What the counters mean

The ASR evaluator now reconstructs deterministic Levenshtein edit paths in memory and emits only corpus-level counts of word and character insertions, deletions, and substitutions. For each level, the three operation counts sum exactly to the corresponding existing edit-distance total. The WER/CER formulas and normalization are unchanged.

Tie-breaking is deterministic (match, substitution, deletion, insertion). Consequently, operation categories are a reproducible decomposition of edit distance, not unique semantic explanations: ambiguous alignments can admit more than one minimum-cost edit path. The counters cannot identify acoustic, linguistic, decoding, reference, or normalization root causes.

## Privacy boundary

No per-clip IDs, audio, references, hypotheses, edit sequences, or per-example diagnostics are written to the report. The operation counts are accumulated in memory and only corpus totals are serialized. Existing temporary-only audio/hypothesis handling and upload prohibitions remain unchanged.

## Interpretation and next steps

Use the counts to decide whether aggregate errors are predominantly insertions, deletions, or substitutions, then design controlled follow-up experiments. Do not infer the cause from these counters alone. Root-cause claims require additional independently controlled evidence. Any human-gold evaluation requires two independent Persian annotators and independent adjudication; model-generated labels and synthetic fixtures are not substitutes.

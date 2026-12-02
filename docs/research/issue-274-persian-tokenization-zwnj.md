# Issue #274 — Persian tokenization and normalization diagnostic plan

**Status:** investigation opened; no new model-quality result or corpus-level normalization delta is claimed.

**Isolation:** this work starts from `main` at `fcb8067847df6552c1c0a7352c64a6314cfd48f0` on branch `research/issue-274-persian-tokenization-zwnj`. It does not modify PR #248's evaluated branch or the historical 50-clip baseline.

## Exact-head aggregate evidence

Manual run #46841551923 on PR #248 head `4e28bdb5ce2db3b64adecd8fdfd5234debb023c0` reports WER 0.740741 (260/351 words) and whitespace-excluded CER 0.341772 (459/1,343 characters). Word edit operations are 25 insertions, 42 deletions and 193 substitutions; character operations are 89 insertions, 110 deletions and 260 substitutions. These aggregate counts indicate substitution-heavy scoring errors but do not reveal their linguistic or acoustic causes.

The artifact intentionally contains no per-clip references or hypotheses. Therefore the exact 50 utterances cannot be re-tokenized from the published artifact, and no real-corpus ZWNJ or normalization sensitivity delta can be computed from it. Do not reconstruct or invent examples.

## Scorer implementation comparison

Two existing Persian scoring paths use materially different policies:

| Dimension | M1 Qwen scorer: `eval/issue47/qwen_transcription.py` | STT benchmark scorer: `scripts/benchmark_stt.py` (`fa-norm-v1`) |
|---|---|---|
| Unicode form | NFKC | NFC |
| Arabic/Persian folding | Yeh, Alef Maksura, Kaf, selected Heh form; Persian and Arabic digits to ASCII | Yeh/Alef variants, Kaf, selected Arabic letter variants; Persian and Arabic digits to ASCII |
| Combining marks | Replaced by a space when Unicode category is Mn | Listed Arabic diacritics removed |
| Tatweel | Not explicitly removed | Removed |
| ZWNJ U+200C | Not explicitly treated as a boundary; category Cf survives | Replaced by a space (token boundary) |
| Punctuation | Replaced by a space | Replaced by a space |
| Symbols | Replaced by a space | Not generally removed by the punctuation rule |
| Whitespace | Collapsed after normalization | Collapsed; then split into tokens |
| CER denominator/input | Character edit distance after removing spaces | Character edit distance over space-joined normalized tokens (spaces count) |
| Raw companion score | None in this report | Raw NFC+whitespace score is also emitted |

This is a scorer-policy mismatch, not proof that either policy is universally correct. It means WER/CER values from these two paths must not be compared as if they shared one normalization contract. In particular, ZWNJ treatment can change word boundaries, token counts and WER; CER definitions also differ.

## Diagnostic work plan

1. Preserve the current M1 WER/CER and edit-operation totals as immutable historical baseline values. Never rewrite the scorer or baseline in place to improve a score.
2. Add a diagnostic-only policy matrix over local, rights-approved reference/hypothesis rows. Each row remains local; outputs contain only aggregate counts.
3. Compare named policies independently: canonical M1 NFKC policy; existing `fa-norm-v1` NFC policy; NFC with ZWNJ preserved; NFC with ZWNJ treated as a boundary; NFC with ZWNJ removed; and a conservative raw NFC+whitespace policy.
4. For each policy, report WER, CER with its exact character denominator definition, reference/hypothesis token totals, token-count delta, insertions/deletions/substitutions, and sample count. Do not compare the M1 whitespace-excluded CER to a space-inclusive CER without labeling the distinction.
5. Add synthetic unit cases for:
   - U+200C between morphemes and at token edges;
   - Persian Yeh/Kaf versus Arabic Yeh/Kaf;
   - Alef variants and Heh variants;
   - Persian and Arabic digits;
   - combining marks, tatweel, punctuation, symbols and repeated whitespace;
   - NFC versus NFKC compatibility characters;
   - token boundaries and empty/whitespace-only inputs.
6. Keep normalization policy IDs and versions explicit in every diagnostic output. Do not change the production/M1 default based on synthetic fixtures.
7. Attribute substitutions only when independently reviewed evidence supports it. Aggregate edit operations alone are not causal or phonetic diagnosis.

## Data and claim boundaries

- No full ASR rerun is needed for tokenizer-only unit tests.
- A corpus-level sensitivity analysis requires the original local text rows under lawful access; those rows must not be uploaded or committed.
- If the approved local data is unavailable, report the corpus-level sensitivity as unmeasured rather than infer it from aggregate JSON.
- The current benchmark is bounded, model-filtered Common Voice scripted read-speech, not representative natural speech or human-gold accuracy.

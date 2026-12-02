# Persian read-speech human-gold benchmark protocol

**Status:** protocol draft; annotation is not authorized or started.

## Purpose and claim boundary

This protocol defines a human-reviewed evaluation of Persian scripted read speech for VoxPipe. Its target population is limited to eligible Persian clips in the official Mozilla Common Voice Scripted Speech 27.0 release. It does not represent spontaneous conversation, all Persian dialects, streaming audio, diarization, or real-world customer recordings.

The existing 50-clip Qwen run is a model-filtered operational baseline. It is not the sampling frame, gold data, or a quality threshold for this benchmark. The benchmark sample must be selected independently of every ASR model, prompt, and decoding configuration under evaluation.

## Rights and access gate

Before downloading or assigning any clip for annotation:

1. Record the exact official publisher release, version, locale, archive checksum, license identifier, and applicable publisher terms.
2. Verify that the license and contributor consent/notice permit the intended human annotation, controlled storage, and the specific aggregate publication plan. A public CC0 archive label is necessary provenance, not a substitute for checking the complete applicable terms and privacy obligations.
3. Obtain documented approval for the annotation environment, annotator access, retention period, and deletion procedure.
4. Do not use mirrors, third-party copies, private recordings, or any source outside the approved release.
5. If any right or consent condition is uncertain, stop before annotation and record the missing approval. Do not infer permission from public availability.

Audio, source sentence text, clip paths/IDs, speaker IDs, annotator identities, raw labels, and adjudication notes remain in an access-controlled workspace. They must not be uploaded as GitHub artifacts or committed to this repository. Publish only approved aggregate results and non-identifying provenance.

## Population and sampling frame

The population is all archive entries that satisfy the pre-registered technical eligibility rules below after the official archive checksum and inventory have been verified. This is a read-speech benchmark; it must not be described as a representative sample of conversational Persian.

### Eligibility

- Locale is exactly Persian (`fa`) in the verified official release.
- The referenced audio exists in the verified archive and passes bounded media probing and full decode validation.
- Audio is mono or is converted using one documented, deterministic channel policy; the original is retained only in the controlled workspace.
- Duration is within the pre-registered 1–15 second range.
- The clip is not corrupt, empty, truncated, or a duplicate under the documented content-hash check.
- No inclusion decision uses an ASR hypothesis, model confidence, language-ID output from a candidate ASR system, or any model-derived quality estimate.

### Exclusions

Exclude missing/corrupt audio, unsupported media, duplicate audio, clips outside the duration range, and entries whose locale or source provenance cannot be verified. Record exclusion counts by broad reason only. Do not publish clip IDs, sentence text, speaker IDs, or per-example exclusion details.

### Selection

1. Freeze the archive version, checksum, metadata snapshot, eligibility rules, and code revision before selection.
2. Build the eligible frame without running any evaluated ASR model.
3. Select a deterministic pseudo-random ordering using a published protocol version and seed. Derive the ordering from a cryptographic hash of the protocol seed and a stable internal clip key; keep the key-to-clip mapping private.
4. Use duration bands (1–3, >3–6, >6–15 seconds) for stratified sampling, with allocation proportional to the eligible frame. Do not stratify on speaker demographics or other sensitive attributes.
5. Keep the final test sample frozen. Never replace a clip because an ASR model fails, abstains, or produces a poor hypothesis. Technical exclusions discovered before annotation are logged and handled under the pre-registered rule; post-freeze exclusions are reported and never silently replaced.
6. Keep a separate pilot sample for annotator training and instruction refinement. Pilot clips and labels are excluded from the final test set and must not be used for model or prompt tuning.

### Sample size and uncertainty

Use a pilot of at least 50 eligible clips to estimate annotation workload and speaker-clustered metric variance; pilot clips are not part of the final test set. Set the final sample size before drawing the test split, using a documented precision calculation targeting a 95% confidence-interval half-width no greater than 0.05 for corpus WER, with resampling clustered by speaker where the private metadata permits. Use a minimum of 200 final clips; increase the sample if the pilot-based calculation requires it. If the archive or resource budget cannot support the calculated sample, publish the achieved precision and limitation rather than presenting the sample as representative.

The sample-size calculation and seed are frozen before any evaluated model is run on the final test set.

## Human transcription and adjudication

- Recruit two qualified Persian-proficient annotators and one independent Persian-proficient adjudicator. Qualification and conflict-of-interest checks are documented privately.
- Both annotators independently transcribe every final-test clip, blind to model outputs, each other's work, and the source reference text.
- The adjudicator independently reviews disagreements and applies the pre-registered policy. The adjudicator must not be one of the two primary annotators.
- Annotators record unintelligible spans and uncertainty using a versioned convention; they must not guess words to improve agreement.
- Measure and report pre-adjudication agreement using a specified tokenization and alignment procedure. Preserve adjudication decisions privately.
- No synthetic labels, model-generated transcripts, or rule-generated references may be treated as human gold.

## Normalization and scoring policy

Version the transcription guide before final annotation. It must specify:

- Unicode normalization (NFC), Persian/Arabic character normalization, zero-width non-joiner handling, punctuation, diacritics, numerals, and whitespace;
- treatment of fillers, repetitions, partial words, code-switching, names, and unintelligible spans;
- tokenization and edit-distance conventions for WER and CER;
- how empty references, empty hypotheses, and excluded spans are handled.

Apply the same frozen normalization to human references and model hypotheses. Report raw and normalized metric definitions separately; do not silently strip whitespace or punctuation. Compute corpus WER/CER from aggregate edit counts and aggregate reference lengths, and report confidence intervals with the sampling method and limitations.

Do not set a pass/fail quality threshold until the target population, final sampling method, annotation policy, agreement results, and uncertainty are established. A threshold must be justified as a product requirement, not chosen to make an existing model pass.

## Model isolation and leakage controls

- Freeze the final test manifest and its digest before inference.
- Keep the final test manifest and reference transcripts unavailable to model developers and tuning workflows.
- Do not use final-test clips, transcripts, or adjudication results for prompt/model selection.
- Run each candidate model against the same frozen audio set and decoding policy; document immutable model revision and runtime configuration.
- Publish aggregate-only metrics and confidence intervals. Never publish per-clip hypotheses, references, audio, speaker identifiers, or alignment rows.

## Required evidence before closing this issue

- Verified official dataset provenance and explicit rights/consent approval for annotation and intended publication.
- Frozen eligibility, sampling, normalization, annotation, and adjudication protocols.
- Qualified independent annotators and adjudicator confirmed and available.
- Pilot completed outside the final test set; final sample size and seed frozen before model inference.
- Two independent transcripts per final clip, adjudication, agreement statistics, and a frozen test split.
- Aggregate WER/CER, uncertainty, model/runtime provenance, and explicit population limitations.
- Privacy review confirms that only approved aggregate information is published.

Until those resources and approvals exist, this document is a planning artifact only. It does not establish human-gold data, model accuracy, or production readiness.

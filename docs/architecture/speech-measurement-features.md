# Speech Measurement Features

## Scope and claim boundary

The assessment layer reports descriptive timing measurements from an immutable transcript revision and existing word alignment. It does not produce a universal fluency/proficiency score, demographic or biometric judgment, or human assessment. Word timing is evidence for timing, not a substitute for phonetic evaluation.

## Version 1 features

- Speaking rate: aligned word count per full source-audio minute.
- Articulation rate: aligned word count per union-of-word-intervals minute; overlapping intervals are counted once in active duration.
- Pause count, median duration and nearest-rank p95: same-speaker inter-word gaps at or above the configured minimum (default 200 ms).
- English disfluency proxies: count tokens in the versioned `en-filler-v1` inventory (um, uh, erm, er, hmm) and adjacent same-speaker repeated-token candidates within 500 ms. These are lexical candidates, not a diagnosis or proof of intent.
- Pronunciation and prosodic evidence: explicitly unavailable until phonetic alignment, acoustic features and their language-specific evaluation contracts are declared. Disfluency proxies are unavailable for undeclared languages.

Every feature includes its unit, source interval, derivation, normalization, transcript/asset identity, immutable revision, provider/model, source audio digest, algorithm version, source segment IDs, confidence and confidence coverage, and the complete feature configuration. Provider-reported word confidence is not calibrated; it is marked provider-reported/not-calibrated and is populated only when every aligned word has a confidence value.

Short clips, insufficient word counts, low-quality audio, missing word alignment, and missing speaker attribution for pause distribution return explicit unavailable states. Audio quality is an input state supplied by an upstream evaluator; this module does not claim to detect noise. Unknown quality remains labelled unknown. Timing features are available only when provider word alignment exists and are not normative scores.

## Language support

Speaking rate and articulation rate are word-alignment-only measurements. They do not imply language-independent proficiency comparability. Pronunciation and prosody remain unavailable for every language until their capabilities are declared and validated. Lexical disfluency proxies are available only for English; other languages receive an explicit unsupported-language abstention. An unsupported or undeclared language capability is reported as unavailable, never assigned a zero score.

## Evaluation boundary

Synthetic fixtures verify deterministic calculations and abstention behavior only. They are not natural-speech accuracy evidence. Read-speech results, when available, must identify their exact corpus, language, source revision and environment; they cannot be generalized to natural conversation.

## API

The authenticated endpoint is `GET /v1/transcripts/{transcript_id}/assessment` and requires `transcript:read`. It selects the latest immutable transcript revision by default, supports an explicit revision and one feature filter, and audits successful reads. The API reports audio quality as unknown unless a trusted upstream quality state is persisted; clients cannot supply or override that state.

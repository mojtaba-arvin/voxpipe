# Speech Measurement Features

## Scope and claim boundary

The assessment layer reports descriptive timing measurements from an immutable transcript revision and existing word alignment. It does not produce a universal fluency/proficiency score, demographic or biometric judgment, or human assessment. Word timing is evidence for timing, not a substitute for phonetic evaluation.

## Version 1 features

- Speaking rate: aligned word count per full source-audio minute.
- Articulation rate: aligned word count per union-of-word-intervals minute; overlapping intervals are counted once in active duration.
- Pause count, median duration and nearest-rank p95: same-speaker inter-word gaps at or above the configured minimum (default 200 ms).
- Pronunciation evidence: explicitly unavailable until a language-specific phonetic alignment/scoring contract exists.

Each feature includes its unit, derivation, interval, transcript/asset identity, immutable revision, algorithm version, source segment IDs, confidence and confidence coverage. Confidence is populated only when every aligned word has a confidence value; partial confidence is not silently averaged as if complete.

Short clips, insufficient word counts, low-quality audio, and missing word alignment return explicit unavailable states. Audio quality is an input state supplied by an upstream evaluator; this module does not claim to detect noise. Unknown quality remains labelled unknown. Timing features are descriptive and must not be presented as a normative score.

## Evaluation boundary

Synthetic fixtures verify deterministic calculations and abstention behavior only. They are not natural-speech accuracy evidence. Read-speech results, when available, must identify their exact corpus, language, source revision and environment; they cannot be generalized to natural conversation.

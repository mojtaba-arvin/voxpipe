# Speech Assessment Evaluation Protocol v1

## Reproducible command

Run the repository-owned synthetic conformance workload from the repository root:

```bash
PYTHONPATH=src python -m voxpipe.speech.evaluation --commit "$(git rev-parse HEAD)" --output artifacts/speech-assessment-evaluation.json
```

The command creates a deterministic run identity from the protocol version, feature algorithm version, commit SHA and fixed input manifest. Re-running the same commit in the same environment produces the same aggregate metrics. The environment is recorded separately so results from different machines are not presented as directly interchangeable.

## Input manifest

The fixed synthetic cases cover:
- baseline word alignment with assigned speaker;
- short clip;
- missing word alignment;
- a silence-only clip;
- low-quality audio-quality state (without raw signal data);
- unassigned speaker;
- undeclared language-specific capability.

Only case metadata is included in the output. Audio, transcript text, source IDs, embeddings and per-sample values are never written.

## Metrics and claim boundary

For each feature the output reports sample count, available/unavailable count, abstention reason counts and aggregate numeric minimum/maximum/mean where values exist. Availability is not a confidence probability. Provider-reported confidence is not calibrated.

Synthetic fixtures validate deterministic implementation and abstention behavior only. They are not natural-speech accuracy evidence. Pronunciation, disfluency and prosody remain unavailable until their language-specific capabilities and evaluation contracts are implemented. No human-labelled corpus is a release dependency.

## Read-speech and human labels

If authorized read-speech data becomes available, it must be evaluated by a separate explicitly named dataset protocol that records language, dataset version, sample count, consent/authorization, transcript revision, environment and feature version. Its metrics must be labelled dataset-specific and must not be generalized to natural conversation. Human proficiency labels and human-judged accuracy remain optional/non-gating.

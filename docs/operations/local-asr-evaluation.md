# Private local ASR evaluation on a user-owned corpus

This optional workflow lets a self-hosted VoxPipe operator evaluate an existing local ASR model against audio and references they are authorized to process. It is separate from the public FLEURS benchmark and does not require VoxPipe maintainers to acquire, publish, or host the corpus.

## Inputs

Keep the existing `speech-corpus-manifest.v1` unchanged. The local-only resource map uses the separate `local-asr-resource-map.v1` contract:

```json
{
  "schema_version": "1.0.0",
  "manifest_sha256": "<sha256 of the exact manifest file bytes>",
  "items": [
    {
      "sample_id": "sample-001",
      "audio_path": "audio/sample-001.wav",
      "reference_path": "references/sample-001.txt"
    }
  ]
}
```

The paths are relative to the configured corpus root. Each sample ID must occur exactly once and must match the manifest. The runner rejects absolute paths, traversal, symlinks, duplicate resource paths, missing resources, unsupported audio formats/tasks, split mismatches, and audio/reference bytes whose SHA-256 differs from the manifest.

Supported first-slice task: `asr`. The requested split must exactly match the split declared by the manifest. Audio formats: WAV, MP3, M4A/MP4, FLAC, OGG, Opus and WebM. Limits: 10,000 samples, 512 MiB per audio file, 1 MiB per reference, 4 GiB total audio, 64 MiB total reference text, 4 hours per sample and 6 hours total audio duration.

## Local-only execution

Provision the model directory and weights before running. The CLI sets `local_files_only=True`; a missing local model fails rather than downloading weights. The model revision is an explicit operator-declared identifier and is recorded as such; this runner does not independently attest the model directory.

```sh
mkdir -m 700 -p ./private-results
PYTHONPATH=src python scripts/run_local_asr_evaluation.py \
  --corpus-root ./private-corpus \
  --manifest ./private-corpus/manifest.json \
  --resource-map ./private-corpus/resource-map.v1.json \
  --split test \
  --model-path /opt/models/faster-whisper-small \
  --model-id faster-whisper-small \
  --model-revision <operator-pinned-revision> \
  --output-dir ./private-results/run-001
```

No hosted provider, network download, API credential, or provider egress is enabled. The runner reuses `FasterWhisperAdapter`, `SpeechToTextService`, and `scripts/benchmark_stt.py`; it does not duplicate model inference or WER/CER implementations.

## Private outputs and claim limits

The output directory must be new. It is created with mode 0700; files use mode 0600. `results.private.jsonl` contains per-item references and hypotheses and must remain in the user's private local boundary. `summary.json` and stdout contain aggregate metrics and content-free provenance only; they do not contain raw reference/hypothesis text or local absolute paths. Ordinary CI uses only synthetic fixtures and never downloads user audio or publishes private transcripts.

Reports identify corpus revision, license, attribution, consent basis, manifest/resource digests, selected split, provider/model revision, configuration, normalization version, environment and aggregate metrics. References are labelled user-provided and not independently adjudicated human gold. WER/CER applies only to the supplied corpus and split. The scorer reports raw metrics and `fa-norm-v1`; that normalization is Persian-oriented, so raw scores should be used when interpreting non-Persian corpora.

This optional diagnostic does not establish representativeness, natural-conversation performance, diarization/VAD quality, medical readiness, or production accuracy. It does not alter FLEURS provenance/results, public/customer corpus separation, ingestion tenant isolation, retention/erasure, or the closed human-gold/natural-conversation decisions.

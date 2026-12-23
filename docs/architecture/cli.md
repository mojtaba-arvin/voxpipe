# VoxPipe CLI

The first-party CLI provides an authenticated path to upload audio, inspect ingestion state, retrieve the completed speech transcript and search transcript segments without creating a second processing or storage path.

## Configure

Start the local stack with [the guided local quickstart](local-quickstart.md), then configure:

```sh
set -a
. ./.env
set +a
export VOXPIPE_API_URL=http://127.0.0.1:8080
```

The bearer token must be kept out of shell history, source control, and command-line arguments. Use HTTPS for non-loopback endpoints. Upload requires `ingestion:write`, status requires `ingestion:read`, transcript retrieval requires `transcript:result:read`, and transcript search requires `transcript:read`.

## Commands

Run from a repository checkout:

```sh
PYTHONPATH=src python scripts/voxpipe_cli.py ingest ./meeting.wav --wait
PYTHONPATH=src python scripts/voxpipe_cli.py result SESSION_UUID --wait
PYTHONPATH=src python scripts/voxpipe_cli.py status SESSION_UUID
PYTHONPATH=src python scripts/voxpipe_cli.py search 'جلسه فروش' --language fa
```

Ingestion incrementally computes file size and SHA-256, creates an idempotent session, streams the file to private staging, and finalizes a durable ingestion job. The command prints the session/job identifiers. With `ingest --wait`, it polls only until ingestion processing completes; it does not wait for speech transcription.

The speech workflow is asynchronous and durable. Use `result SESSION_UUID --wait` to poll the tenant-scoped result endpoint until the immutable transcript revision is available. The command returns the transcript, segment timing, word timing and provenance. A bounded timeout does not cancel the workflow; retry the same result command later. Terminal speech-workflow failures return a bounded error code. Use `--limit` and `--offset` for pagination; pin `--transcript-id` and `--revision` from the first completed response when fetching later pages.

Search returns tenant-scoped transcript segments with source and timing provenance. It uses the existing Persian-normalized lexical API; it does not claim vector/hybrid ranking. The default API URL is loopback, ordinary HTTP request timeout is 30 seconds, upload timeout is 30 minutes (configurable with `--upload-timeout`), and ingestion/transcript wait timeouts default to 30 minutes.

## Safety boundaries

- Tenant ID, storage paths, retention policy and provider selection remain server-controlled.
- Authentication and PostgreSQL tenant isolation remain authoritative.
- Redirects are not followed; remote plaintext HTTP is rejected; API responses are capped at 1 MiB.
- Upload streams from disk with a declared content length and is not loaded wholesale into memory.
- Process exit or wait timeout does not cancel an already queued ingestion or speech workflow.
- Audio is sent only to the configured VoxPipe API. The CLI does not activate hosted STT or incur provider spend.

## Operational health

Use the tenant-scoped aggregate view when a token has the dedicated `operations:read` capability:

```bash
PYTHONPATH=src python scripts/voxpipe_cli.py health --window-hours 24
```

The window is bounded to 1–168 hours (default 24). The response includes ingestion/job state counts, retry and recent processing-failure counts, completed processing duration, pending queue age, active/expired leases, and dead-letter depth. It contains no transcript/audio content, storage paths, token values, or raw error details. This is a point-in-time operational summary, not an alerting/SLO system or a cross-tenant administrator view.


## Structured extraction

After a transcript is completed and the workflow worker has an explicitly configured structured provider, request evidence-grounded extraction for its immutable revision:

```sh
PYTHONPATH=src python scripts/voxpipe_cli.py extract TRANSCRIPT_UUID --revision 1
PYTHONPATH=src python scripts/voxpipe_cli.py extraction EXTRACTION_UUID --wait
```

The API returns an `extraction_id` immediately. The first command is idempotent for a transcript revision; the second polls the durable workflow and returns entities, events, topics, relations, action items, evidence spans and provider/model provenance. A bounded wait timeout does not cancel the durable workflow; repeat the same `extraction` command later. The extraction token needs `transcript:extract` and `structured:read` in addition to the transcript-read/upload scopes used by the local quickstart. The bounded audio-excerpt HTTP endpoint is not a CLI command; it requires the separate `evidence:excerpt:read` scope and an immutable evidence reference. See [the consumer API example](../../contracts/examples/consumer-api.md) and [evidence resolution architecture](evidence-resolution.md). See [structured intelligence](structured-intelligence.md) for local Ollama configuration and security boundaries.

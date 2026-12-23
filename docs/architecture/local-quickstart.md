# Guided local quickstart

This disposable, single-host stack runs the Go Consumer API, Python ingestion worker, PostgreSQL 16/pgvector and the local speech workflow worker. It requires Docker Engine with Docker Compose v2 and Python 3.11+ on the host. No hosted STT provider, API key, or paid service is enabled.

## Start and verify the complete speech path

From the repository root:

```sh
python3 scripts/dev_quickstart.py up
```

The runner creates a private `.env` file (mode 0600) with random local database passwords, a random tenant UUID and a random API bearer token. The API receives only the token's SHA-256 digest. Do not commit or share `.env`.

The command builds the API, ingestion worker and speech workflow image; starts PostgreSQL; applies migrations; creates the least-privilege application role; provisions the pinned local Faster-Whisper tiny model; and starts the workers. It generates a short eSpeak speech sample inside the workflow-worker image, uploads it through the first-party CLI, waits for durable ingestion, then separately waits for the asynchronous speech workflow and prints the actual transcript result. This verifies upload, media validation, durable ingestion, local STT and tenant-scoped transcript retrieval. It does not claim human-reviewed transcription quality.

The API is published only on `127.0.0.1:8080`; PostgreSQL is not published to the host. The local token includes only the scopes required by this quickstart: ingestion read/write, transcript read/result, transcript extraction and structured result read.

## Use your own audio

Load the generated local token into the current shell:

```sh
set -a
. ./.env
set +a
export VOXPIPE_API_URL=http://127.0.0.1:8080
```

Upload a file and wait for ingestion:

```sh
PYTHONPATH=src python scripts/voxpipe_cli.py ingest ./meeting.wav --wait
```

Copy the printed `session_id`, then wait for and retrieve the actual transcript:

```sh
PYTHONPATH=src python scripts/voxpipe_cli.py result SESSION_UUID --wait
```

Search transcript segments using the existing Persian-normalized lexical search:

```sh
PYTHONPATH=src python scripts/voxpipe_cli.py search 'موضوع موردنظر'
```

The `ingest --wait` command waits only for upload/ingestion processing. Speech transcription is a separate durable workflow; `result --wait` is the command that waits for the transcript. A transcript wait timeout does not cancel the durable workflow; run the same `result SESSION_UUID --wait` command again.

For a non-blocking check, omit `--wait` from `result`; it returns `pending`, `not_ready`, or the completed transcript. Large transcripts can be paged with `--limit` and `--offset`; pin `--transcript-id` and `--revision` from the first result when fetching later pages.

## Stop and preserve data

```sh
python3 scripts/dev_quickstart.py down
```

This stops and removes containers but preserves PostgreSQL, staging, object-store and model-cache volumes. Running `up` again reuses the same `.env` and data. To delete all local demo data and the cached model deliberately, use `docker compose -f compose.yaml down -v`.

## Security and deployment boundary

- The API is bound to loopback; the database has no host-published port.
- Static digest authentication is enabled only for this local bootstrap. It is not a production identity configuration.
- The bootstrap refuses any database other than `voxpipe_dev` and requires the local PostgreSQL superuser to apply migrations and grants.
- API and worker connect as `voxpipe_app`, verified as `NOSUPERUSER NOBYPASSRLS`; tenant RLS remains enabled.
- Audio staging is a private shared named volume, and the object store is a separate named volume. This remains a single-host filesystem topology.
- The STT model is downloaded from its pinned public model revision during first setup. Audio remains in the local stack; no hosted inference provider is contacted.
- This quickstart does not configure production TLS termination, OIDC, backups, retention scheduling, high availability, or deployment capacity.

The compose stack is intended for local evaluation and development, not production deployment.


## Optional structured extraction

The local quickstart demonstrates real audio upload, local Faster-Whisper transcription, transcript retrieval and lexical search. Structured extraction is an optional additional local inference capability; it is not silently enabled and does not use a hosted provider by default.

To enable it, install Ollama on the host. In one terminal, start it with `OLLAMA_HOST=0.0.0.0:11434 ollama serve` so the Docker worker can reach it; restrict inbound access with the host firewall to the local Docker bridge. In a second terminal, pull a model such as `qwen2.5:3b` and retrieve its immutable digest from `http://127.0.0.1:11434/api/tags`. Add these values to `.env`:

```dotenv
VOXPIPE_STRUCTURED_LLM_ENDPOINT=http://host.docker.internal:11434/v1
VOXPIPE_STRUCTURED_LLM_MODEL=qwen2.5:3b
VOXPIPE_STRUCTURED_LLM_MODEL_VERSION=<exact-model-digest>
VOXPIPE_STRUCTURED_LLM_TRUSTED_HTTP_HOSTS=host.docker.internal
```

Recreate the workflow worker:

```sh
docker compose -f compose.yaml --profile speech up -d --force-recreate api workflow-worker
```

Then use the `transcript_id` and `revision` from the completed transcript response:

```sh
PYTHONPATH=src python scripts/voxpipe_cli.py extract TRANSCRIPT_UUID --revision 1
PYTHONPATH=src python scripts/voxpipe_cli.py extraction EXTRACTION_UUID --wait
```

The generated quickstart token includes the dedicated `transcript:extract`, `structured:read` and `evidence:excerpt:read` scopes. The worker sends transcript text only to the explicitly configured Ollama-compatible endpoint. The exact model digest is persisted as provenance. No hosted API key is needed. Extraction quality is model-dependent; evidence validation guarantees exact source-span binding, not semantic truth. Review high-impact claims.

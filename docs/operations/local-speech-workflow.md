# Local speech workflow worker

The local speech workflow is a separate VoxPipe worker. The ingestion API and ingestion worker remain independently deployable; the workflow worker consumes durable workflow rows created for accepted audio file uploads.

## Local execution

Run:

```sh
python scripts/dev_quickstart.py up
```

The quickstart starts PostgreSQL, the Consumer API, the ingestion worker, model provisioning and the workflow worker. It generates a short eSpeak WAV sample inside the local worker image, submits it through Consumer API v1, waits for durable ingestion, then polls the tenant-scoped transcript result endpoint until the real local Faster-Whisper result is available and prints it. The sample is synthetic speech audio; the transcript is produced by the actual model, not a fixture or fake provider.

Stop the stack without deleting data:

```sh
python scripts/dev_quickstart.py down
```

The model cache is stored in the dedicated `models_data` volume. The first run downloads the public model; later restarts reuse the pinned cache and do not require model downloads. `docker compose down -v` removes the database, staging, object and model-cache volumes.

## Model provenance and runtime

- Repository: `Systran/faster-whisper-tiny`
- Immutable revision: `d90ca5fe260221311c53c58e660288d3deb8d356`
- License: MIT
- Runtime: Faster-Whisper on CPU with `int8` compute.
- Required files: `config.json`, `model.bin`, `tokenizer.json`, `vocabulary.txt`.
- Model provisioning is performed by `scripts/prepare_local_stt_model.py` in a one-shot container with network access.
- The workflow worker mounts the model cache read-only and sets `local_files_only=true`; it cannot silently download or use a hosted STT provider.
- The model cache is separate from ingestion staging and object storage.

The worker image installs the optional STT dependencies only when built with `VOXPIPE_INSTALL_STT=1`. The API image and ingestion-only worker do not require Faster-Whisper. The STT dependency set pins PyAV `18.1.1`: Faster-Whisper `1.2.1` still passes `metadata_errors` to `av.open`, an argument removed in PyAV `19`. The workflow-worker image runs a local decoder smoke test during build; remove this compatibility pin only after a released Faster-Whisper version and the real local speech E2E pass with PyAV 19.

## Durable scheduling and recovery

The workflow worker runs a tenant-scoped scheduler beside the workflow executor. It scans accepted `file_upload` audio assets that have no transcript and no matching workflow. It creates a deterministic `speech-transcription:v1:<asset_id>` idempotency key and stable workflow, step and transcript UUIDs.

The workflow row is the durable scheduling record. A crash before workflow creation leaves the asset eligible for the next scan; a crash after creation is safe because the unique tenant/idempotency constraint prevents duplicate workflows. The workflow executor uses its existing leases, heartbeats, retries and Postgres journal.

Consumer API v1 result retrieval remains tenant-scoped. It reports pending while a workflow is pending/running, returns the transcript when completed, and returns a bounded failure code when the workflow fails, is cancelled, or completes without persisting a transcript. Internal workflow, step, model and provider identifiers are not returned as public result metadata.

## Local environment

The standalone Compose profile uses one configured local tenant. The workflow worker's `VOXPIPE_WORKFLOW_TENANT_ID` is an explicit deployment allowlist; it is not read from an ingestion request body. Production multi-tenant deployments must run a scheduler/worker with an explicit tenant allowlist or a reviewed tenant-discovery mechanism.

No hosted transcription credentials are required for this local workflow.

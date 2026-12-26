# Independent Consumer API example

This example uses only VoxPipe's public HTTP API. The caller's identity provider issues a bearer token that VoxPipe validates and maps to a tenant and capability set. The consumer must not send a tenant ID, storage key, object path, or product account/device identifier as an authorization decision.

## Configure

```bash
export VOXPIPE_API_URL="http://127.0.0.1:8080"
export VOXPIPE_API_TOKEN="<token-issued-for-a-tenant-with-ingestion-read-and-write>"
export AUDIO_FILE="./sample.wav"
export IDEMPOTENCY_KEY="$(python -c 'import uuid; print(uuid.uuid4())')"
export AUDIO_SIZE="$(wc -c < "$AUDIO_FILE" | tr -d ' ')"
export AUDIO_SHA256="$(sha256sum "$AUDIO_FILE" | cut -d ' ' -f 1)"
```

Use HTTPS outside a local development environment. The token must have `ingestion:write` for creation/upload/finalization, `ingestion:read` for status and asset lookup, `transcript:result:read` for transcript results, `transcript:extract` and `structured:read` for extraction, `evidence:excerpt:read` for evidence audio, and `transcript:read` for search.

## 1. Create an ingestion session

```bash
curl --fail-with-body --silent --show-error \
  -X POST "$VOXPIPE_API_URL/v1/ingestions" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN" \
  -H "Idempotency-Key: $IDEMPOTENCY_KEY" \
  -H "Content-Type: application/json" \
  --data "$(python -c 'import json,os; print(json.dumps({"expected_size_bytes":int(os.environ["AUDIO_SIZE"]),"expected_sha256":os.environ["AUDIO_SHA256"],"source":{"kind":"file_upload"}}))')" \
  > ingestion.json

export SESSION_ID="$(python -c 'import json; print(json.load(open("ingestion.json"))["session_id"])')"
export UPLOAD_URL="$(python -c 'import json; print(json.load(open("ingestion.json"))["upload_url"])')"
```

The response contains a session ID and an upload URL. The server owns the tenant association, asset ID, staging reference, and storage lifecycle.

## 2. Upload the audio bytes

```bash
curl --fail-with-body --silent --show-error \
  -X PUT "$VOXPIPE_API_URL$UPLOAD_URL" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN" \
  -H "Content-Type: application/octet-stream" \
  --data-binary "@$AUDIO_FILE"
```

VoxPipe verifies the actual byte count and SHA-256 against the session declaration. Upload retry is whole-file and idempotent; byte-range resumable upload is not part of this API version.

## 3. Finalize and create the durable processing job

```bash
curl --fail-with-body --silent --show-error \
  -X POST "$VOXPIPE_API_URL/v1/ingestions/$SESSION_ID/finalize" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN"
```

The `202 Accepted` response includes `session_id`, `job_id`, and the initial job state. Processing continues asynchronously after the HTTP request returns.

## 4. Poll session and job status

```bash
curl --fail-with-body --silent --show-error \
  "$VOXPIPE_API_URL/v1/ingestions/$SESSION_ID" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN"
```

The tenant-scoped status response includes the session state and, when a job exists, its ID, state, attempt counts, and last stable error code. It may also include the accepted asset ID or a sanitized failure code/retryability flag. There is no separate public `/jobs/{id}` route in v1; the ingestion session is the status resource for its processing job.

Session states: `created`, `receiving`, `finalizing`, `queued`, `processing`, `completed`, `failed`, `cancelled`, `expired`.

Job states: `pending`, `leased`, `completed`, `dead`, `cancelled`.

## Capabilities and boundaries

| Capability | Scope |
|---|---|
| Create, upload, finalize, cancel | `ingestion:write` |
| Read ingestion status and asset metadata | `ingestion:read` |
| Search transcript segments | `transcript:read` |
| Retrieve immutable ingestion transcript results | `transcript:result:read` |
| Index an immutable transcript revision | `transcript:index` |
| Tenant-safe queue/worker aggregates | `operations:read` |
| Request extraction for an immutable transcript revision | `transcript:extract` |
| Read structured extraction state and evidence-backed result | `structured:read` |
| Request a bounded audio excerpt for an authorized evidence reference | `evidence:excerpt:read` |

Asset and transcript responses intentionally omit tenant IDs and private storage references. Hybrid retrieval is optional and fails closed unless a local embedding model is explicitly provisioned and the tenant has an index for that model version.

Stable URL major version: `/v1`. The OpenAPI document's `info.version` is the current contract revision, not a promise that the service has published a stable production release. Breaking changes require a new URL major version and migration guidance.


## 5. Retrieve and pin the completed transcript revision

Poll the result endpoint until `state` is `completed`. The first completed page supplies the immutable transcript ID and revision used by extraction, evidence and search:

```bash
curl --fail-with-body --silent --show-error \
  "$VOXPIPE_API_URL/v1/ingestions/$SESSION_ID/result?limit=100&offset=0" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN" \
  > transcript-result.json

export TRANSCRIPT_ID="$(python -c 'import json; print(json.load(open("transcript-result.json"))["result"]["transcript_id"])')"
export TRANSCRIPT_REVISION="$(python -c 'import json; print(json.load(open("transcript-result.json"))["result"]["revision"])')"
```

For additional pages, keep the same `transcript_id` and `revision` and advance the returned offset. Never combine segments from different transcript revisions.

## 6. Request structured knowledge extraction

Structured extraction is an optional durable workflow. Configure the endpoint, model and immutable version on both the API and workflow worker, and configure any provider key only on the worker, before calling this endpoint. The API returns `503 STRUCTURED_EXTRACTION_NOT_CONFIGURED` when no provider is configured; it never silently selects a hosted provider.

Use the `transcript_id` and `revision` from the completed transcript result:

```bash
curl --fail-with-body --silent --show-error \
  -X POST "$VOXPIPE_API_URL/v1/transcripts/$TRANSCRIPT_ID/extractions" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data "{\"revision\":$TRANSCRIPT_REVISION}" \
  > extraction.json

export EXTRACTION_ID="$(python -c 'import json; print(json.load(open("extraction.json"))["extraction_id"])')"
```

The API enqueues one tenant-scoped durable workflow for that immutable transcript revision. Repeating the request returns the same workflow and does not enqueue a duplicate provider call.

## 7. Poll and retrieve the structured result

```bash
curl --fail-with-body --silent --show-error \
  "$VOXPIPE_API_URL/v1/extractions/$EXTRACTION_ID" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN"
```

The result contains typed entities, events, topics, relations and action items, exact transcript evidence spans and provider/model provenance. A failed workflow returns only a bounded error code. Exact evidence validation binds claims to source text and word timing; it does not prove semantic truth or replace human review for high-impact decisions. See [structured intelligence architecture and local Ollama setup](../../docs/architecture/structured-intelligence.md).


## 8. Request a bounded evidence audio excerpt

Use the exact immutable evidence reference returned by a transcript/evidence workflow. Replace every placeholder in the JSON file with values from that reference; the quote must match the exact transcript text. The request never accepts a storage key, object path, tenant ID, host or URL.

```json
{
  "evidence_reference": {
    "schema_version": "1.0.0",
    "transcript_id": "<transcript-uuid>",
    "transcript_revision": 1,
    "segment_id": "<segment-uuid>",
    "start_char": 0,
    "end_char": 12,
    "quote": "<exact transcript text>"
  },
  "padding_before_ms": 250,
  "padding_after_ms": 250,
  "format": "wav"
}
```

Save that body as `excerpt-request.json`, then stream the returned bytes directly to a file:

```bash
curl --fail-with-body --silent --show-error \
  -X POST "$VOXPIPE_API_URL/v1/evidence/excerpt" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary @excerpt-request.json \
  --output excerpt.wav
```

The token must include `evidence:excerpt:read`. The response is a private, non-cacheable WAV or MP3 byte stream; save it directly rather than expecting a signed URL. Padding is bounded to 5 seconds on each side, and the server applies additional tenant, source-size, duration and concurrency limits. A `404` does not reveal cross-tenant references; expired or erased source media returns `410`. See [evidence resolution and excerpt access](../../docs/architecture/evidence-resolution.md).


## 9. Search transcript segments

Search is tenant-scoped lexical full-text search and does not require the optional embedding service. Pin the immutable transcript revision when searching a specific result:

```bash
curl --fail-with-body --silent --show-error --get \
  "$VOXPIPE_API_URL/v1/transcripts/search" \
  -H "Authorization: Bearer $VOXPIPE_API_TOKEN" \
  --data-urlencode "q=delivery confirmation" \
  --data-urlencode "transcript_id=$TRANSCRIPT_ID" \
  --data-urlencode "revision=$TRANSCRIPT_REVISION" \
  --data-urlencode "limit=20" \
  --data-urlencode "offset=0"
```

The response contains matching segments, source time ranges, transcript revision and evidence references. Search requires `transcript:read`; it never returns tenant IDs or storage paths.

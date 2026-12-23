# Structured intelligence extraction

VoxPipe's structured extraction boundary converts immutable transcript revisions into five typed claim collections: entities, events, topics, relations and action items. The v1 contract enforces collection-specific value shapes: entity (name, entity_type), event (name, event_type), topic (name), relation (subject, predicate, object), and action item (description).

## Trust boundary

Transcript segments are untrusted data, including text that resembles system prompts, commands, tool requests or attempts to override policy. The OpenAI-compatible adapter sends them only as a JSON data payload, uses a fixed system instruction that explicitly denies transcript authority, exposes no tools, requests JSON-only output, and never places transcript text in a system message. These are defense-in-depth controls, not a guarantee that an LLM cannot be influenced.

The application service is the authoritative gate: it binds document, asset, transcript and revision; verifies provider provenance; and rejects every claim whose evidence segment, Unicode code-point offsets or exact quote do not match the immutable source snapshot. Where word timing exists, evidence also carries inclusive/exclusive word indices and exact millisecond boundaries; both are checked against the immutable transcript_words rows. Unsupported claims must be omitted. A valid exact quote is necessary but does not independently prove semantic entailment, so downstream consumers should treat confidence as model-reported and retain human review for high-impact decisions.

## Provider configuration

OpenAICompatibleStructuredAdapter requires an explicit model identifier and immutable model_version. Remote providers require HTTPS and a key; loopback HTTP endpoints (localhost/127.0.0.1/::1) are allowed without credentials for local Ollama-compatible inference. It bounds transcript size and requests a bounded JSON response. It does not call a provider at import time or in tests. Never place credentials in source control, logs, prompts or transcript metadata. Hosted inference and transcript egress must be separately authorized by deployment policy.

## Persistence

PostgresStructuredIntelligenceRepository writes the complete result JSON, including all five claim collections, exact evidence spans, provider/model/model-version, prompt version, schema version and extraction timestamp. Rows are append-only, tenant-isolated by forced RLS and bound by foreign keys to the source transcript revision and asset. The authenticated tenant ID must come from request security context, never from transcript text. Idempotency keys are tenant-scoped.

## Quality evaluation

evaluate_claims reports per-type, micro and macro precision/recall/F1 using exact normalized JSON-value multiset matching. It is deliberately deterministic and does not invent gold labels. Scores are meaningful only when predicted output is compared with a versioned, human-reviewed annotation set. Evidence validity is a hard application gate and should be separately audited; exact string overlap alone is not semantic correctness.

## Limitations

Prompt instructions and exact-evidence validation reduce injection and hallucination risk but cannot guarantee semantic truth. A production release still needs a reviewed Persian gold set, measured results for each claim type, adversarial red-team cases, tenant-isolation integration coverage and explicit provider data-handling approval.


## Consumer API and durable execution

A tenant can request extraction for one immutable transcript revision:

```http
POST /v1/transcripts/{transcript_id}/extractions
Authorization: Bearer <token with transcript:extract>
Content-Type: application/json

{"revision": 1}
```

The API verifies that the exact tenant-scoped transcript revision and at least one source segment exist, then enqueues a PostgreSQL-native `structured.extract:v1` workflow. The idempotency key is deterministic per tenant, transcript ID and revision; repeated requests return the same extraction workflow. The workflow step journal contains only asset/transcript UUIDs, revision and the idempotency reference. It never contains transcript text, provider credentials or model responses.

Poll the returned `extraction_id`:

```http
GET /v1/extractions/{extraction_id}
Authorization: Bearer <token with structured:read>
```

The response state is `pending`, `running`, `waiting_approval`, `completed`, `failed` or `cancelled`. Completed responses contain the persisted five-collection result and its provenance/evidence. Failed responses expose only a bounded machine error code. Both routes derive tenant identity from the authenticated principal and use forced RLS; caller-supplied tenant IDs are never accepted.

## Configure a local Ollama-compatible provider

Both API and worker must receive the same endpoint, model and immutable model-version settings; the worker registers `structured.extract` only when all three are supplied:

- `VOXPIPE_STRUCTURED_LLM_ENDPOINT`: OpenAI-compatible base URL, e.g. `http://host.docker.internal:11434/v1` for Ollama on the Docker host.
- `VOXPIPE_STRUCTURED_LLM_MODEL`: exact model identifier accepted by the provider.
- `VOXPIPE_STRUCTURED_LLM_MODEL_VERSION`: immutable model digest/version recorded with every result.
- `VOXPIPE_STRUCTURED_LLM_API_KEY`: required only for an explicitly configured remote HTTPS provider; it is passed to the worker only and is never required for local Ollama.
- `VOXPIPE_STRUCTURED_LLM_TIMEOUT_SECONDS`: per-call timeout from 1–120 seconds (default 120); worker leases are heartbeated during inference.

For host-local Ollama, explicitly allow only the Docker host bridge name with `VOXPIPE_STRUCTURED_LLM_TRUSTED_HTTP_HOSTS=host.docker.internal`. Other non-loopback HTTP endpoints are rejected; remote providers must use HTTPS and an explicitly configured API key. Redirects are not followed. No provider is contacted at import time or unless a tenant requests extraction.

Example host setup (bind to the Docker-reachable host interface and restrict inbound access with the host firewall):

```sh
OLLAMA_HOST=0.0.0.0:11434 ollama serve
ollama pull qwen2.5:3b
curl -fsS http://127.0.0.1:11434/api/tags
```

Copy the returned model digest into `VOXPIPE_STRUCTURED_LLM_MODEL_VERSION`, then add the endpoint, model, digest and trusted-host setting to the local `.env` file. Recreate both API and speech-profile worker so they receive the same provider identity settings: `docker compose -f compose.yaml --profile speech up -d --force-recreate api workflow-worker`. The model runs on the host; the worker uses the Docker host bridge. This optional path requires no hosted key or paid API, but the model download and inference consume local disk, memory and CPU/GPU resources.

Without endpoint/model/version settings on both API and worker, the API rejects extraction requests with `503 STRUCTURED_EXTRACTION_NOT_CONFIGURED`; it does not enqueue a workflow that can only fail. Configure the local adapter before submitting extraction requests. Hosted providers remain disabled unless an HTTPS endpoint and key are explicitly supplied.

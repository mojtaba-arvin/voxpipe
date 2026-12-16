# External Orchestrator Execution Contract

**Contract status:** Implemented against the existing VoxPipe Consumer API; this document adds no new runtime endpoint or compatibility promise.

## Purpose and ownership

An external orchestrator may decide **when** to submit an authorized audio asset and **what downstream workflow** to run after VoxPipe returns a result. VoxPipe owns media validation, ingestion, durable job creation, worker execution, provider/model routing, retries, transcript persistence, provenance, and tenant isolation.

The adapter boundary is the authenticated, versioned HTTP Consumer API. It is provider-neutral: callers do not select a speech vendor, model, storage backend, worker, queue, or tenant database. The MCP stdio server is another thin client of the same API, not a second execution engine.

This is a control-plane contract plus a separate byte-transfer step. It is not a webhook, streaming transcription, remote procedure call that holds open until inference completes, or a promise of a stable pre-1.0 API.

## Canonical lifecycle

| Step | HTTP operation | Required capability | Orchestrator responsibility |
|---|---|---|---|
| 1. Submit | `POST /v1/ingestions` (`createIngestion`) | `ingestion:write` | Generate and persist a stable idempotency key; provide expected byte size, SHA-256, and allowlisted source metadata. |
| 2. Transfer | `PUT /v1/ingestions/{session_id}/content` (`uploadIngestionContent`) | `ingestion:write` | Use the relative `upload_url` returned in the session response. It resolves to VoxPipe's authenticated content endpoint; it is not a presigned URL or an external storage destination. Stream the exact bytes there, and do not proxy through a model provider. |
| 3. Enqueue | `POST /v1/ingestions/{session_id}/finalize` (`finalizeIngestion`) | `ingestion:write` | Treat HTTP 202 as durable acceptance, not processing completion. |
| 4. Observe | `GET /v1/ingestions/{session_id}` (`getIngestion`) | `ingestion:read` | Poll with bounded backoff until a terminal state; persist the session ID across orchestrator restarts. |
| 5. Retrieve | `GET /v1/ingestions/{session_id}/result` (`getIngestionResult`) | `transcript:result:read` | Retrieve only after completion; pin the returned transcript ID and revision across result pages. |
| Optional cancel | `DELETE /v1/ingestions/{session_id}` (`cancelIngestion`) | `ingestion:write` | Cancel only when business policy permits; handle conflict if work is already terminal. |
| Optional erase | `POST /v1/ingestions/{session_id}/erasure` (`requestIngestionErasure`) then `GET /v1/erasures/{erasure_id}` (`getIngestionErasure`) | `ingestion:erase` for POST; `ingestion:read` for GET | Use only for an authorized deletion request; read-only consumers may poll the tenant-scoped erasure lifecycle separately. |

The operation IDs and request/response schemas in [the Consumer OpenAPI contract](../../contracts/openapi/ingestion.v1.yaml) are authoritative. This table is a consumer-oriented mapping, not a replacement schema.

## Submission and idempotency

1. Compute the byte count and SHA-256 from the exact file that will be uploaded.
2. Generate an unpredictable, stable idempotency key for the logical submission (16–128 permitted characters). Persist it before making the request.
3. Submit the same key and identical request after an ambiguous transport failure. VoxPipe returns the original session for an identical retry and rejects a conflicting reuse; never generate a fresh key merely because the response was lost.
4. Upload the exact bytes with `PUT /v1/ingestions/{session_id}/content` using `Content-Type: application/octet-stream`. The current contract exposes no byte-range or offset parameter. If a transfer is interrupted, inspect the session and upload outcome before retrying; do not assume resumability or finalize based only on the client's byte counter.
5. Call finalize only after upload succeeds. Finalize creates the durable processing job; it does not wait for speech processing.

The tenant is derived from the verified bearer principal. A caller must not send a tenant ID as an authorization selector. Keep the bearer token in the orchestrator's secret manager and use HTTPS except for explicitly local loopback development.

## Observation, retries, and terminal handling

- A network timeout while submitting is ambiguous: retry with the exact same idempotency key and payload.
- A network timeout during upload does not prove that the full object was accepted. Follow the session state and upload response; do not finalize based on a client-side byte counter alone.
- A successful finalize response (202) means the job is durably queued. It is not a completion signal.
- Poll status using bounded exponential backoff with jitter and a maximum interval appropriate to the orchestrator's execution budget. Honor `Retry-After` on rate limiting. Do not poll faster than necessary.
- Retry transient transport errors, HTTP 408/425/429, and server-side 5xx responses with bounded backoff. Do not automatically retry authorization failures, validation failures, idempotency conflicts, or other deterministic 4xx responses.
- Treat `completed`, `failed`, `cancelled`, and `expired` as terminal session outcomes. A terminal session is not reopened; a new logical attempt uses a new idempotency key.
- A client-side wait timeout does not cancel VoxPipe's durable job. Retain the session ID and resume observation later.
- Result retrieval is immutable and paginated. Pin `transcript_id` and `revision` from the first result page for all subsequent pages; do not silently combine revisions.

## Minimal language-neutral request sequence

```http
POST /v1/ingestions
Authorization: Bearer <secret>
Idempotency-Key: <persisted-key>
Content-Type: application/json

{
  "expected_size_bytes": 123456,
  "expected_sha256": "<64-hex-sha256>",
  "source": { "kind": "import" }
}
```

The response supplies a server-generated `session_id` and a relative `upload_url` such as `/v1/ingestions/{session_id}/content`. Resolve that path against the configured VoxPipe API origin and stream the original bytes there; it does not redirect the upload to a separately signed object-storage URL.

```http
PUT /v1/ingestions/<session_id>/content
Authorization: Bearer <secret>
Content-Type: application/octet-stream

<exact original audio bytes>
```

After the upload endpoint returns HTTP 204, finalize the session:

```http
POST /v1/ingestions/<session_id>/finalize
Authorization: Bearer <secret>
```

After HTTP 202, poll:

```http
GET /v1/ingestions/<session_id>
Authorization: Bearer <secret>
```

When the session is completed, retrieve the immutable result:

```http
GET /v1/ingestions/<session_id>/result?limit=100&offset=0
Authorization: Bearer <secret>
```

The examples intentionally omit concrete credentials, tenant identifiers, provider choices, and storage references. Use the exact field definitions and response semantics from OpenAPI rather than assuming these abbreviated examples are complete payloads.

## Security and privacy invariants

- Send audio only to the configured VoxPipe API endpoint. The orchestrator must not independently forward audio to an STT provider.
- Never put bearer tokens, raw audio, transcript text, hypotheses, private storage references, or customer identifiers into orchestration logs, task labels, metrics, or public artifacts.
- Do not accept caller-supplied tenant IDs, provider/model overrides, arbitrary callback URLs, storage paths, or credentials as execution parameters.
- Grant only the scopes required by the operations used. Result access requires the separate `transcript:result:read` capability.
- Keep provider egress disabled unless the deployment separately enables and authorizes it. Provider selection and retry safety remain VoxPipe policy.
- Cancellation and erasure are distinct operations. A cancelled job is not proof of data erasure; erasure has its own durable status.
- The API's pre-1.0 versioning policy applies. Application release versions, API compatibility, persisted schemas, and OCI image digests are independent versioning surfaces.

## Adapter conformance

An external adapter is conformant only if its tests prove:

1. Same-key/same-payload retry returns one logical session; conflicting key reuse is surfaced as a deterministic error.
2. Orchestrator restart resumes from a persisted session ID without duplicate submission.
3. HTTP 202 is treated as accepted/queued, never completed.
4. Polling is bounded, jittered, rate-limit-aware, and stops on terminal states.
5. Result pagination pins one immutable transcript revision.
6. Tenant identity and permissions are derived solely from the bearer principal.
7. Logs and emitted telemetry exclude credentials, audio, transcript content, private storage references, and raw provider errors.
8. Cancel and erase remain separate workflows with separate authorization and completion semantics.
9. No provider-specific behavior or second durable queue is introduced in the adapter.

## Explicit non-guarantees

The current contract does not provide webhooks, event streaming, chunk-resumable uploads, a public SDK, cross-tenant orchestration, exactly-once external side effects, or a stable v1 API compatibility guarantee. An orchestrator may poll and deduplicate its own downstream actions, but it must not infer that VoxPipe can guarantee exactly-once delivery to an external system.

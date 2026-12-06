# Provider and backup retention register

This register separates three independent facts:

1. **Local erasure** — VoxPipe's active staging objects, durable source objects, database asset rows and derived transcript data have been verified absent.
2. **Provider retention** — each external provider's content, request metadata and usage records have their own status and evidence.
3. **Backup/legal-hold retention** — copies in backups and records subject to legal hold are tracked independently.

A successful local erasure is not an end-to-end erasure receipt.

## Public API semantics

OpenAPI contract version: `1.5.0`.

- `state` is a backward-compatible alias for `local_state`.
- `local_state=completed` means VoxPipe verified active local absence only.
- `provider_state` summarizes provider-specific records.
- `backup_retention.state` and `legal_hold.state` are independent.
- `end_to_end_state=completed` is permitted only when local deletion is complete, all applicable provider data is verified deleted or not required, applicable backup expiry is verified, and legal-hold status is resolved.
- `end_to_end_state=retention_exception` means local deletion may be complete but provider, backup or legal-hold evidence remains unresolved.
- `review_after` is a review date, not an expiry guarantee. `expires_at` is populated only when the provider explicitly documents expiry and VoxPipe can verify it.

No audio, transcript text, embeddings, provider response bodies or credentials are stored in the provider-retention event ledger. It stores opaque provider request references, data categories, status, reason codes, evidence URLs and policy review/expiry timestamps. The ledger is tenant-scoped and append-only.

## Provider capability register

| Provider / data category | Status recorded | Evidence and limits |
|---|---|---|
| Deepgram audio/transcript content | `policy_opt_out_requested` when `mip_opt_out=true` is sent | This records the request flag, not a deletion receipt or provider confirmation. |
| Deepgram request metadata / logs | `retained_by_policy` | Deepgram documents a 90-day request-log access window. This is recorded as `review_after`, not a guaranteed deletion timestamp. |
| Deepgram summarized usage | `retained_by_policy` | Deepgram documents summarized usage beyond the request-log window; no expiry is asserted. |
| Local Faster-Whisper | `not_required` | Inference runs inside the VoxPipe-controlled runtime; no external speech provider receives the audio. |
| OpenAI-compatible structured extraction (evaluation adapter) | `unsupported` for remote endpoints; `not_required` for explicit loopback endpoints | `OpenAICompatibleStructuredAdapter` is vendor-agnostic and accepts any HTTPS endpoint. Compatibility does not identify a vendor or prove a deletion/retention API. The adapter is used by evaluation tooling and is not wired into the production speech workflow or provider-retention ledger. |
| Any unregistered provider | `unsupported` | No provider deletion or retention behavior is assumed without documented capability and tests. |

First-party Deepgram evidence:
- [Your Data at Deepgram](https://developers.deepgram.com/trust-security/your-data) documents request-level `mip_opt_out=true` behavior for Speech-to-Text content and separately describes retained request metadata and usage.
- [Logs and usage data](https://developers.deepgram.com/docs/using-logs-usage) documents the request-log access window and usage summaries.
- [Redact usage](https://developers.deepgram.com/docs/redact-usage) is distinct from MIP opt-out; it must not be described as deletion of request metadata.

The current adapter sends `mip_opt_out=true` and records the returned opaque request ID when available. VoxPipe does **not** have a documented per-request Deepgram deletion API or a deletion receipt for usage metadata. Do not mark those categories `verified_deleted`.

The OpenAI-compatible structured-extraction adapter is not a supported production provider. Its `provider_name` is the generic value `openai-compatible`, and its endpoint may be any HTTPS service. For a remote endpoint, classify provider deletion as `unsupported` until the vendor is explicitly identified and its retention/deletion contract and request reference are integrated; do not assume OpenAI API semantics. A loopback endpoint creates no external-provider copy and remains a local retention responsibility. Do not use the remote adapter in a production ingestion path or mark it `verified_deleted`.

## Backup retention

Current repository evidence does not establish a production PostgreSQL backup expiry policy, object-store backup expiry, immutable backup purge, or restore-point deletion workflow. Therefore the API reports:

- `backup_retention.state=unknown`
- `reason_code=NO_CONFIGURED_BACKUP_EXPIRY_POLICY`
- `expires_at=null`

A successful test backup/restore rehearsal is not evidence that production backups expire or are purged. Do not set `expired` until the configured policy and an operational verification prove it.

## Legal holds

Migration `0018_create_legal_hold_registry.sql` adds a tenant-scoped registry and append-only lifecycle event ledger. The privileged API requires `operations:admin` and a stable operator identity:

- `POST /v1/legal-holds` registers a tenant, asset or session scope with explicit data categories, a protected reason reference, review date and optional expiry.
- `GET /v1/legal-holds/{hold_id}` returns the bounded record without the sensitive legal reference or actor digests.
- `POST /v1/legal-holds/{hold_id}/review` records a review and next review date.
- `POST /v1/legal-holds/{hold_id}/release` records an authorized release with a bounded reason code.

The registry stores opaque actor references and the protected reason reference separately. The append-only event ledger contains only event type, actor digest and bounded lifecycle metadata; it never stores the legal reference, audio, transcript, embedding or provider payload. Expiry is derived from `expires_at`; expired and released records remain available for audit. Tenant RLS applies to both tables.

Erasure responses read the applicable tenant/session/asset hold state for the `audio_transcript_content` category. Active local-media holds prevent an end-to-end completion claim. The worker now acquires a shared tenant advisory lock plus exclusive session/asset locks, re-checks the registry while holding those locks, and retains them across object and metadata deletion. Legal-hold registration takes the conflicting exclusive tenant/scope transaction locks, so a committed hold cannot race past the destructive boundary. Deferred erasures remain in the durable `held` state with `LEGAL_HOLD_ACTIVE`; release or expiry makes them claimable again without consuming retry budget. Provider-only categories are evaluated from the tenant-scoped legal-hold registry and exposed as `legal_hold.provider_state` in erasure responses. Asset-scoped provider holds can be registered after local asset metadata deletion when a retained provider-retention event remains as the durable scope anchor; session and tenant scopes remain available. Provider deletion adapters remain separate in #358. Unknown remains distinct from no applicable hold.

## State model

Provider retention events support:

- `accepted` — provider acknowledged a deletion request; this is not proof that deletion completed and is exposed as aggregate `pending`.
- `pending` — provider operation or evidence is outstanding.
- `retryable` — the provider operation failed transiently and can be retried under its documented idempotency contract.
- `policy_opt_out_requested` — a documented opt-out flag was sent; provider deletion is not proven.
- `verified_deleted` — a documented provider deletion operation completed and a verifiable receipt/reference exists.
- `retained_by_policy` — provider retains this data category under its documented policy.
- `unsupported` — no documented/testable provider operation exists.
- `failed` — an attempted operation failed.
- `not_required` — no external provider copy exists for this category.

The aggregate provider state is deterministic: `failed` dominates; otherwise accepted/pending work remains `pending`, then `retryable`, `unsupported`, `retained_by_policy`, `policy_opt_out_requested`, and finally `verified_deleted`/`not_required`. Separate provider request references are aggregated independently; acceptance is never promoted to `verified_deleted`.

Backup states support `unknown`, `pending`, `expired`, `retained_by_policy`, `failed`, and `not_required`. Legal-hold states support `unknown`, `active`, `released`, and `not_required`.

The API never upgrades `policy_opt_out_requested`, `retained_by_policy`, `unsupported`, or `unknown` to `verified_deleted`. Local completion remains separately observable even when end-to-end status is a retention exception.

## Operational acceptance gaps

1. The current inventory covers Deepgram STT, local Faster-Whisper STT and the evaluation-only OpenAI-compatible structured-extraction adapter. No current production external provider exposes a documented request-level deletion operation and verifiable receipt. Deepgram's MIP opt-out is not deletion; request metadata and usage remain `retained_by_policy`. A remote generic LLM endpoint remains `unsupported` until its actual vendor and retention contract are identified and integrated. No deletion adapter is planned until a provider exposes a supported request-level operation and verifiable receipt; reopen #358 when such a provider is introduced.
2. Configure and verify PostgreSQL and object-store backup expiry, including immutable snapshots and restore points.
3. Establish an authorized legal-hold registry and release process.
4. Keep Ghif's account-erasure contract bound to `local_state`, `provider_state`, `backup_retention`, `legal_hold`, and `end_to_end_state`; never map local completion to end-to-end deletion.


### Deployment note

Apply PostgreSQL migration `0017_provider_retention_deletion_outcomes.sql` before deploying an API build that writes `accepted` or `retryable` provider events. The migration changes only the event-status constraint; existing event rows and request references are retained. Roll out the schema before the application so older instances continue to read the expanded status set safely. Do not mark an event `verified_deleted` unless the provider's documented deletion operation has completed and its receipt/reference has been verified.

# Provider erasure and retention register

**Last verified:** 2026-12-03  
**Scope:** VoxPipe's built-in local speech path, optional Deepgram hosted STT path, active object storage, and repository-managed PostgreSQL records. This register records documented capabilities, not a claim that a production deployment has been configured or verified.

## Provider inventory

| Component | Content sent/stored | Deletion or retention evidence | Status boundary |
|---|---|---|---|
| Faster-Whisper local adapter | Audio is processed by the VoxPipe worker; no hosted STT request is required. | No third-party provider copy is created by this adapter. VoxPipe's active staging/object/database cleanup applies. | Local cleanup can be verified by storage and database checks; host snapshots and backups remain operator-managed. |
| Deepgram Nova-3 hosted adapter | Audio is sent to Deepgram's hosted /v1/listen endpoint only when the optional adapter is explicitly activated. | VoxPipe now always sends mip_opt_out=true. Deepgram documents this as Zero Data Retention: audio, text and transcripts are not stored after the response. Request metadata and usage logs are still recorded. The published logs/usage documentation says logs are available for up to 90 days; summarized usage is not limited to 90 days. | Content deletion after response is covered by the provider's documented ZDR behavior when the flag is accepted. Metadata/usage records are not deleted by VoxPipe. No per-request content deletion endpoint or automatic metadata-log purge guarantee is established here. No live request, API key, account setting or provider-side audit has been verified for this repository. |
| S3-compatible staging/object storage | Staged audio and durable source objects, when S3 storage is configured. | VoxPipe issues idempotent delete operations and verifies the current object key is absent with HEAD. ADR-0046 requires the active tenant-object bucket to remain unversioned until an all-version hard-delete path exists. | A missing current key does not prove that historical versions, object-lock copies, provider snapshots or backups are gone. Versioned active buckets are not accepted for completed erasure. |
| PostgreSQL | Sessions, asset metadata, transcript revisions, speakers, segments, words, embeddings, structured extractions and workflow records. | Deleting the tenant-scoped audio asset cascades through transcript and source-linked derived rows via declared foreign keys. RLS and tenant-scoped repository operations remain in force. | Active database rows can be checked after deletion. Database backups/snapshots are not purged by the erasure worker and no repository-defined backup expiry schedule was found. |
| Local filesystem | Local staging and object-store roots, when selected. | The worker removes the staged source and durable object and verifies object-store absence through the storage adapter. | Filesystem snapshots, host backups, replicas and operator copies are outside the application's verified deletion boundary. |

## Deepgram request policy

The adapter must not rely on the provider's default Model Improvement Program setting. Deepgram documents that mip_opt_out=true opts a pre-recorded transcription request out of MIP and provides Zero Data Retention for audio, text and transcripts after the response. It still records request metadata and usage logs. VoxPipe therefore sends this flag unconditionally and does not expose a caller-controlled switch.

References:
- [Deepgram — Your Data at Deepgram](https://developers.deepgram.com/trust-security/your-data)
- [Deepgram — Logs & usage data](https://developers.deepgram.com/docs/using-logs-usage)

VoxPipe does not currently persist a provider deletion receipt or prove a project-level account configuration. The optional hosted adapter remains disabled by default; no live Deepgram request or production credential is evidenced by repository CI. If a deployment overrides the adapter, removes the opt-out flag, or cannot verify that the flag was accepted, it must treat provider retention as unresolved and must not report end-to-end erasure completion.

## Backup expiry and legal exceptions

- The repository contains PostgreSQL backup/restore rehearsal tooling, but no configured production backup schedule, retention period, immutable-backup expiry, or deletion API for historical backup snapshots.
- ADR-0046 explicitly keeps the active tenant-object bucket unversioned until a verified hard-delete path covers historical versions. The separate versioned recovery bucket is a recovery test boundary, not a production customer-data retention guarantee.
- Deepgram request metadata and usage logs remain under the provider's own retention/access rules even when ZDR is used for content. The published documentation describes a 90-day log access window and unbounded summarized usage history; it does not establish a VoxPipe-controlled deletion mechanism for those records.
- No application-level legal-hold model or legal-exception registry is implemented. A deployment subject to a legal hold must record the applicable basis, data category, owner and expiry outside this API until a versioned exception field and audit workflow are implemented. Do not silently convert a legal hold into a successful deletion.
- Operators must configure and document database backup, filesystem snapshot, object-store versioning/object-lock and disaster-recovery expiry before offering an end-to-end deletion SLA. If an applicable backup can still contain the data and its expiry cannot be verified, report an explicit retention exception or keep erasure non-terminal; do not claim completed deletion.

## Erasure lifecycle and verification

1. **accepted** — the tenant-scoped request and idempotency key are durably recorded. No deletion is implied.
2. **pending / processing** — a worker has a lease or the request is waiting for bounded retry. The request remains non-terminal.
3. **completed** — only after the active staging object is absent, the active durable object is absent, the asset row is absent, and the database cascade has been verified for all source-linked transcript/derived rows. Provider content must either be absent under an evidenced ZDR policy or have a verified provider deletion receipt. Applicable backup/legal exceptions must be returned explicitly; without an implemented exception response, do not claim end-to-end completion while such copies may remain.
4. **failed** — a permanent or exhausted retry failure. It is not a synonym for deleted; the response must retain a stable error code and indicate that data may remain.

Deletion retries must be idempotent. Workers claim rows with tenant-scoped leases; expired leases are reclaimable after restart. Each delete is followed by an absence check where the storage interface supports it. A failure at any step must keep the request non-terminal, record a sanitized machine error and retry with bounded backoff. Never log audio, transcript text, provider response bodies, credentials, object keys or tenant identifiers.

## Open acceptance gaps

- Add real PostgreSQL integration assertions proving that transcript revisions, segments, words, speakers, embeddings, structured extractions and workflow rows are absent after an erasure, while a second tenant remains unchanged.
- Add a durable retention-exception representation to the versioned erasure response before claiming backup/legal-hold-aware end-to-end completion.
- Verify retry exhaustion transitions to failed and that restart/lease reclamation cannot produce a false completed.
- Verify active S3 deployment bucket versioning/object-lock policy and backup expiry in the actual deployment environment.
- Record provider request references and a verified Deepgram project policy only if a deployment enables the hosted adapter. Do not invent historical request receipts.

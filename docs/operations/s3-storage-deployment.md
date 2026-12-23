# S3-compatible storage deployment and recovery

## Scope and readiness boundary

S3-compatible storage is optional. Local filesystem storage remains the default for the guided quickstart and single-node development. The S3-backed topology allows the Go API and Python worker to run in separate containers without a shared staging filesystem.

The API exposes:
- `GET /health/live`: process liveness only;
- `GET /health/ready`: database/schema and configured staging backend readiness;
- `GET /health/dependencies`: content-free `database` and `object_storage` states.

A ready response proves the current API process can reach PostgreSQL and its configured staging backend. It does not prove object durability, backup completeness, queue drain SLOs, worker progress, RPO/RTO, multi-region replication or customer-traffic capacity.

## Runtime identities and permissions

Use separate runtime identities:

| Process | Credential variables | Allowed object scope |
|---|---|---|
| Go API staging | `VOXPIPE_S3_STAGING_ACCESS_KEY_ID`, `VOXPIPE_S3_STAGING_SECRET_ACCESS_KEY` | `staging/v1/*` only |
| Go API excerpt reader | `VOXPIPE_S3_AUDIO_READ_ACCESS_KEY_ID`, `VOXPIPE_S3_AUDIO_READ_SECRET_ACCESS_KEY` | `s3:GetObject` on `tenant/*` only; no list/write/delete |
| Python worker | `VOXPIPE_S3_ACCESS_KEY_ID`, `VOXPIPE_S3_SECRET_ACCESS_KEY` | `staging/v1/*` and `tenant/*` |
| Provisioner | Provider/admin identity outside VoxPipe runtime | Bucket, lifecycle, versioning and identity administration |

The API rejects half-configured static credential pairs. If its staging pair is absent, the Go SDK uses the API process's own workload/default credential chain; it never falls back to the worker's VoxPipe credential variables. The worker similarly uses its own pair or workload identity.

The API staging policy needs Put/Get/Delete under staging/v1/, plus s3:ListBucketVersions on the bucket ARN conditioned to staging/v1/* and s3:DeleteObjectVersion on staging/v1/* so API-owned staging cleanup hard-deletes every version and delete marker. It must not access tenant/ durable assets. The separate API audio-read policy grants only s3:GetObject on tenant/*; HeadObject is covered by that action, and it cannot list, write, delete or access staging. With SSE-KMS, grant this identity kms:Decrypt only on the configured media key. The worker needs s3:ListBucketVersions on the bucket ARN conditioned to staging/v1/* and tenant/*, plus s3:DeleteObjectVersion on both object prefixes for terminal reconciliation and durable erasure. Do not grant runtime identities bucket administration, lifecycle, versioning configuration or policy-management permissions.

The disposable Silo CI provisions independent API staging, API audio-read, worker and audit users. It proves the staging identity is denied durable-object access, the audio-read identity can read durable objects but cannot list/write/delete or access staging, and the worker retains the required durable operations. Production policies must preserve these boundaries. See `deploy/s3/policies/api-audio-readonly.json`.

## TLS, encryption and checksums

- Use HTTPS for every non-loopback endpoint. Plain HTTP is allowed only for loopback development/test endpoints.
- Explicitly configure server-side encryption (`AES256` or `aws:kms`) and a KMS key when using KMS.
- Ensure the worker identity and provisioner have the necessary KMS permissions for the selected key; do not grant key administration to the runtime identities.
- Preserve immutable conditional writes and SHA-256 verification. Never overwrite an existing staging object with different bytes.
- Do not log credentials, signed URLs, object keys, tenant identifiers, audio bytes or transcript content.

## Staging lifecycle policy

Application reconciliation is the primary cleanup mechanism. Bucket lifecycle expiry is only a safety net for abandoned staging objects; it must not decide whether a job is retryable.

Apply current-object expiry only to staging/v1/. The versioned profile also requires a separate noncurrent-version retention rule for staging/v1/ and an operator-selected noncurrent retention rule for tenant/, plus expired-delete-marker cleanup for both prefixes. Never expire current tenant durable objects or attach a bucket-wide expiry rule.

Calculate the minimum expiry as:

```text
minimum_days = ceil(
  (session_ttl_seconds
   + max_attempts * (job_lease_seconds + worker_max_backoff_seconds)
   + operator_recovery_window_seconds
   + safety_margin_days * 86400) / 86400
)
```

Use the actual deployment values. Increase the operator recovery window for slow incident response, long-running processing or a delayed reconciliation schedule. The disposable CI uses 90 days for both current and noncurrent staging expiry and 30 days for tenant noncurrent versions. These are test values, not production recommendations. CI uses a 30-day recovery window and a 7-day safety margin; its computed staging minimum is lower than 90 days. Production values must be selected by the storage/backup owner and supplied explicitly; the repository has no universal retention default.

A lifecycle policy that expires a live or retryable object is a deployment defect. Do not shorten the expiry to reduce storage costs without changing and revalidating the session, retry and recovery contract.

The API readiness probe uses a reserved, content-free object under `staging/v1/`. Lifecycle may eventually remove it; the next readiness probe recreates and verifies it. It is not associated with an ingestion session.

## Versioning, deletion and backup-retention semantics

PR #360 implements exact-key hard deletion: the storage adapter enumerates every version and delete marker, deletes them in bounded batches, and verifies that none remain. It does not silently downgrade to a delete-marker operation when version listing is denied or fails. The disposable Silo profile now enables versioning on the active bucket and verifies this path with the worker identity for both allowed prefixes:
- tenant/_system/hard-delete/*;
- staging/v1/_system/hard-delete/.
The API staging identity has historical-version permissions only for staging/v1/*; it cannot enumerate or delete tenant/* objects.

The versioned S3-compatible profile requires all of the following:
- Bucket versioning enabled.
- VOXPIPE_S3_STAGING_LIFECYCLE_DAYS and VOXPIPE_S3_STAGING_NONCURRENT_RETENTION_DAYS both meet the computed session/retry/recovery minimum.
- VOXPIPE_S3_TENANT_NONCURRENT_RETENTION_DAYS explicitly set by the storage/backup owner. There is no production default.
- Expired-delete-marker cleanup scoped separately to staging/v1/ and tenant/.
- No lifecycle rule expires current tenant objects.
- The worker identity has ListBucketVersions and DeleteObjectVersion for staging/v1/ and tenant/; the API identity has those permissions only for staging/v1/.

The CI values (staging current/noncurrent 90 days; tenant noncurrent 30 days) are disposable test inputs, not a production retention recommendation. Lifecycle configuration verification proves the configured rule, not that a provider has already executed expiry. Until actual provider expiry evidence is collected, noncurrent versions and backup copies remain retained_by_policy/unknown in the erasure/backup boundary.

Object Lock is disabled by default on the active media bucket. If an operator enables Object Lock or a provider retention hold, hard deletion may be denied; the operation must remain a retention exception and must not be reported as completed. Do not use Object Lock on the active bucket without an approved erasure/hold policy. A separate backup bucket, replication target, snapshot or off-host copy is a distinct retention domain and is not erased by active-bucket hard deletion.

The local filesystem profile has no native object versions. Its backup copies depend on host-volume/snapshot policy, which is not configured or verified by this repository; keep backup retention unknown/retained_by_policy until the host operator supplies evidence. The repository's versioned recovery bucket is disposable CI infrastructure, not a production backup design.

## Recovery procedures

### Retryable ingestion or worker interruption

1. Inspect the tenant-scoped queue using `PYTHONPATH=src python scripts/inspect_ingestion_queue.py --tenant-id <UUID>`.
2. Do not manually delete a staging object while its session/job is pending, leased, retryable or otherwise nonterminal.
3. Allow lease fencing and queue retry to recover the job. The worker verifies the staged object's tenant, size and SHA-256 before durable commit.
4. After a session is terminal, run `PYTHONPATH=src python scripts/reconcile_ingestion.py --tenant-id <UUID>` from a trusted worker/operations environment.
5. If cleanup fails, preserve the object and rerun reconciliation after correcting the provider permission/outage. Reconciliation is idempotent.

### Ambiguous upload result

The Go API uses conditional object creation and checksum verification. If a client or API times out after the provider may have accepted a write, retry the same idempotent operation and let the API reconcile the existing object's size and SHA-256. Never overwrite the key manually.

### Object-store outage or permission denial

1. Check `/health/dependencies` for the content-free database/object-storage state.
2. Verify endpoint reachability, TLS, bucket existence, encryption configuration, KMS grants and the process-specific identity policy.
3. Do not copy credentials between API and worker to bypass a denied prefix.
4. Restore provider access, then allow queued jobs and reconciliation to retry. Preserve all nonterminal staging objects.

### Backup and restore

A production backup plan must coordinate PostgreSQL session/job/asset metadata with the durable object set. A database-only restore is incomplete if referenced object bytes are missing; an object-only restore is incomplete if database references are inconsistent. The local profile has no repository-managed snapshot/expiry policy; the S3 profile's active-bucket lifecycle does not cover off-host backup buckets, replication or provider snapshots. Record those copies as unknown/retained_by_policy until the backup operator supplies the provider policy, retention window, key-recovery owner and restore/expiry evidence. The database/PITR portion remains tracked separately under #327/#362.

Disposable Silo tests prove API compatibility and version-recovery mechanics only. They do not establish a production RPO/RTO, cross-region replication, provider durability or customer-traffic capacity.

## Migration and rollback

- Local storage remains the default and must continue to pass the guided quickstart.
- Switching an existing deployment to S3 requires a controlled copy of durable object bytes and verification of every database reference/checksum; changing the environment variable alone is not a migration.
- Keep the previous storage source available until object counts and checksums reconcile.
- Rollback must preserve the active database/object mapping. Do not point a database containing S3 object references at an empty local object directory.
- Do not remove the local adapter or shared-volume fallback until a deployment-specific migration and recovery rehearsal is complete.

## Disposable verification

The repository CI enables versioning on the disposable active bucket, configures separate current/noncurrent staging retention and tenant noncurrent retention plus delete-marker cleanup, validates the policy against session/retry/recovery settings, verifies a separate versioned recovery bucket, and proves exact-key all-version deletion with both API and worker identities. It then runs the API/worker E2E without a shared staging volume. CI verifies lifecycle configuration and deletion mechanics, not elapsed-time expiry, production backup replication, Object Lock, KMS recovery or off-host restore. It uses generated credentials and disposable Silo/PostgreSQL only; it does not select a production cloud account, bucket, region, KMS key or secret.


## Read-only retention evidence collection

A separate one-shot audit image avoids installing packages on the workstation and keeps audit credentials out of the application worker. Run it from the repository root:

```sh
docker compose -f compose.s3-audit.yaml --profile audit run --rm s3-audit
```

Set these variables in the operator's uncommitted `.env` or secret manager:

- `VOXPIPE_S3_AUDIT_BUCKETS=active:MEDIA_BUCKET;recovery:RECOVERY_BUCKET;backup:OFFSITE_BACKUP_BUCKET;backup-2:SECOND_BACKUP;replica:REPLICA_BUCKET` (include every actual active, recovery, backup and replica bucket; suffix repeated labels with -2, -3, etc.).
- `VOXPIPE_S3_AUDIT_ACCESS_KEY_ID` and `VOXPIPE_S3_AUDIT_SECRET_ACCESS_KEY`: a dedicated read-only audit identity.
- `VOXPIPE_S3_ENDPOINT_URL`, `VOXPIPE_S3_REGION` and `VOXPIPE_S3_ADDRESSING_STYLE` for the target provider.

The identity should have only the required bucket configuration read actions (`GetBucketVersioning`, `GetLifecycleConfiguration`, `GetEncryptionConfiguration`, `GetObjectLockConfiguration`, `GetReplicationConfiguration`, `GetPublicAccessBlock`, `GetBucketPolicy`) and `ListBucketVersions` for each declared bucket. It must not have object read/write/delete or bucket administration permissions.

The JSON output intentionally omits bucket names, object keys, version IDs, policy bodies, KMS key IDs, credentials and provider error text. It reports fingerprints and aggregate version counts only. Pagination is capped at 100 pages per bucket and marked incomplete if the cap or a pagination defect is reached.

**Critical limitation:** this is a point-in-time configuration and version-inventory snapshot. It does not prove that historical versions, off-host backups, replicas, snapshots or provider-side copies have expired. Its `backup_expiry_disposition` is always `unknown`, and `provider_erasure_disposition` is always `not_assessed`. Only attach an authoritative provider/operator deletion or expiry receipt through the separate evidence review; never upgrade the state from this report alone.

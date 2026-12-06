# ADR-0046: Least-privilege S3 deployment and recovery

- **Status:** Accepted
- **Date:** 2026-11-25
- **Decision owners:** VoxPipe architecture
- **Tracking issue:** [VP-0046 / #157](https://github.com/mojtaba-arvin/voxpipe/issues/157)

## Context

VP-0044 introduced optional S3-compatible durable object storage. VP-0045 moved transient upload staging into the same object store and proved the Go API and Python queue worker can run in separate containers without a shared filesystem.

The first implementation deliberately uses one S3 credential pair for both API and worker. This is acceptable for the disposable integration topology but is not a least-privilege production deployment contract. The repository also relies on application reconciliation for cleanup without yet defining a safe bucket lifecycle backstop, versioning policy, or storage-specific readiness signal.

## Proposed decision

### 1. Separate runtime identities

- The Go API receives a staging-only identity. Its static credential pair, when used, is `VOXPIPE_S3_STAGING_ACCESS_KEY_ID` and `VOXPIPE_S3_STAGING_SECRET_ACCESS_KEY`. If these are absent, the API may use its own workload identity/default credential chain; it must never silently reuse the worker's `VOXPIPE_S3_ACCESS_KEY_ID` / `VOXPIPE_S3_SECRET_ACCESS_KEY` pair.
- The Python worker receives the durable-object identity through `VOXPIPE_S3_ACCESS_KEY_ID` and `VOXPIPE_S3_SECRET_ACCESS_KEY`, or its own workload identity/default credential chain.
- Reject half-configured static credential pairs. Do not log either identity, tokens, endpoint credentials, or provider error bodies.
- Keep endpoint, bucket, region, addressing, checksum and encryption configuration common, but keep credentials process-specific.
- The API identity is limited to staging/v1/: conditional PutObject, GetObject/HeadObject for checksum verification, DeleteObject, ListBucketVersions conditioned to staging/v1/*, and DeleteObjectVersion on staging/v1/* for exact-key hard deletion. It must not access tenant/* durable assets or versions.
- The worker identity can read/delete staging/v1/ and create/read/delete tenant/ durable objects. For versioned buckets it also needs ListBucketVersions conditioned to staging/v1/* and tenant/* and DeleteObjectVersion on those object prefixes so reconciliation and erasure can hard-delete every version. Reconciliation does not require unrestricted bucket listing. Runtime identities should not receive bucket-administration, lifecycle, versioning-configuration or policy-management permissions.
- Bucket administration belongs to a separate deployment/provisioning identity. Where supported, use workload roles rather than long-lived static keys.

### 2. Lifecycle and retention safety

- Application reconciliation remains the primary cleanup mechanism. S3 lifecycle expiration is only a safety net for abandoned objects and must never be the mechanism that decides whether a job is retryable.
- The `staging/v1/` lifecycle expiry must be longer than the maximum session lifetime, maximum retry/backoff window, and an explicit operator recovery window, plus a safety margin. Derive the minimum from configured limits; do not hard-code a short TTL.
- Never configure lifecycle rules that expire durable `tenant/*` objects as a side effect of staging cleanup.
- Lifecycle and versioning policy must be verified at deployment time and documented for the selected provider. If the provider cannot prove the required policy, report the storage deployment as not ready rather than guessing.
- PR #360 now provides a verified exact-key hard-delete path for all object versions and delete markers. The active S3-compatible bucket may be versioned only when the explicit lifecycle policy is configured and validated: staging current/noncurrent expiry must exceed session, retry and recovery windows; tenant noncurrent expiry must be operator-selected; expired delete markers must be cleaned by prefix; current tenant objects must never expire through lifecycle. There is no production retention default.
- The disposable Silo profile enables active-bucket versioning and tests hard deletion with the worker identity on tenant/* and staging/v1/*, and with the API staging identity on staging/v1/* only. Production enablement still requires target-account IAM and lifecycle evidence.
- Keep Object Lock disabled on the active media bucket by default. If provider retention/Object Lock prevents deletion, report retained_by_policy/retention_exception; never report successful erasure. Backup buckets, replicas and snapshots are separate retention domains. Local filesystem backups remain host-managed and unknown until operator evidence is supplied.


### 3. Content-free storage readiness

- Keep liveness independent from dependency readiness.
- Expose database and object-store readiness as separate content-free dependency states; do not expose bucket names, object keys, tenant IDs, credentials, or customer content.
- The readiness probe must use only permissions granted to the runtime identity. Avoid requiring broad bucket listing solely for health checks.
- Bound probe timeouts and avoid unbounded S3 requests on every health poll. Define cache/refresh behavior and stale-result semantics before implementation.

### 4. Recovery and operations

Document:
- runtime identity policies and provisioning-only permissions;
- TLS, encryption/KMS, bucket versioning and lifecycle requirements;
- safe staging retention calculation and reconciliation cadence;
- object-store outage, ambiguous upload, checksum mismatch, denied permission and cleanup-failure recovery;
- backup/restore and version-recovery procedures;
- migration and rollback from local storage or a shared-volume deployment;
- observable error/latency/cleanup aggregates without object keys or customer content.

## Verification

- Disposable Silo CI provisions distinct API and worker identities and proves the API cannot read or delete `tenant/*` durable objects.
- The worker can read staging, write durable objects and reconcile staging using its own identity.
- Tests prove missing/half-configured credentials and insecure non-loopback endpoints fail closed.
- Lifecycle tests verify staging current and noncurrent expiry exceed session, retry and recovery windows; tenant noncurrent retention is explicit; current tenant objects are not lifecycle-expired; and expired delete markers are cleaned by prefix.
- The disposable active bucket is versioned. Exact-key all-version deletion is verified using the worker identity for both tenant/* and staging/v1/*, including a prefix-collision guard. The API staging identity has ListBucketVersions/DeleteObjectVersion permissions only under staging/v1/*; the worker identity retains the staging/v1/* and tenant/* scopes. A separate versioned recovery bucket test proves an object can be restored after a delete marker.
- CI verifies lifecycle configuration, not elapsed-time provider expiry or off-host backup/replication. Those remain unknown/retained_by_policy until target-provider evidence exists.
- Fault-injection tests cover transient object-store outage, ambiguous write, denied permissions and cleanup retry.
- All CI uses disposable Silo and generated credentials. No production cloud account, live customer data, paid resource, RPO/RTO or multi-region durability claim is implied.

## Implementation progress

- PR #158 merged as `0ee0756fc67fea611eb59a62e43f2eca9381ff7c`; exact-head CI run `45629633269` passed all seven jobs. The Go API uses a staging-only credential pair or its own workload identity, the Python worker uses separate durable-object credentials, and disposable Silo policies prove the API identity cannot read, write or delete durable tenant objects.
- PR #159 merged as `a22c7e65acf64bb12d235db180b2d5d5c5da4ad6`; exact-head CI run `45633115543` passed all seven jobs. It adds separate database/object-storage readiness, lifecycle safety validation against session/retry/recovery windows, and a dedicated versioned recovery-bucket test. Post-merge main run `45633886907` passed all seven jobs.
- PR #160 merged as `0c61824b0c1bd6f2618c5d7e32f4310c10916df1`; exact-head CI run `45634043287` passed all seven jobs. Fault-injection coverage proves transient S3 reads are surfaced as sanitized storage errors and failed staging deletion remains retryable without losing source bytes or deleting the durable asset.
- Post-merge main validation run `45641155682` passed all seven jobs. VP-0046 is complete for repository scope; production deployment evidence remains target-specific.

- PR #360 merged at `87a6b6b11f1342906436a8bfc1b07acd8bab663c` and implements exact-key hard deletion of all historical versions and delete markers. The #339 slice enables active-bucket versioning in disposable CI and validates worker purge permissions for staging/v1/* and tenant/* plus API purge permissions for staging/v1/* only; production retention values, provider expiry execution, backup copies, Object Lock and key recovery remain target-operator evidence.

## Consequences and limits

- Separate credentials reduce the blast radius of a compromised API process and make the staging/durable boundary enforceable by the storage provider.
- Bucket lifecycle/versioning and storage readiness become explicit deployment contracts rather than undocumented operator assumptions.
- Disposable Silo can verify API compatibility and policy behavior, but it cannot establish real-account IAM correctness, production durability, backup RPO/RTO, multi-region replication or customer-traffic capacity.
- Local filesystem storage and the guided local quickstart remain the defaults.

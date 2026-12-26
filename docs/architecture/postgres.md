# PostgreSQL Metadata Repository

## Deployment role model

`PostgresIngestionRepository` is the multi-node metadata adapter. It requires a PostgreSQL application role that:

- Is not a superuser.
- Does not have `BYPASSRLS`.
- Has only the required table privileges on ingestion tables and append-only (`SELECT`, `INSERT`) access to `transcripts`, `transcript_speakers`, `transcript_segments`, and `transcript_words`; the Go `transcript:read` endpoint itself performs read-only queries.
- Does not own those tables.

The migration enables and forces row-level security. Every repository operation sets the transaction-local `voxpipe.tenant_id` setting, and every query also includes an explicit tenant predicate. Missing tenant context returns no rows under RLS. This protects against accidental query omissions; because the application credential can set the custom tenant context, it is not a defense against compromised application code. Strong isolation against a compromised service requires separate database roles/credentials or a trusted tenant-context boundary.

Recovery and reconciliation scans require an explicit `tenant_id`; the application role cannot perform cross-tenant scans. A scheduler should enumerate authorized tenant IDs through a separate tenant-control-plane boundary and invoke recovery per tenant.

## Migrations

Versioned SQL migrations live in `migrations/postgres/`:

1. `0001_create_ingestion_tables.sql` creates the session and asset tables with tenant-scoped uniqueness.
2. `0002_add_tenant_rls_and_updated_at.sql` adds update timestamps, recovery indexes, and forced RLS policies.
3. `0003_create_durable_ingestion_jobs.sql` adds the tenant-scoped durable job queue, composite tenant/session foreign key, lease invariants, claim/recovery indexes, and forced job-table RLS.

Apply them explicitly with:

```python
from voxpipe.ingestion import apply_migrations

applied = apply_migrations(database_dsn)
```

Migrations are recorded in `voxpipe_schema_migrations`, applied in version order, and each migration is transactional. The runner does not run automatically when the application starts.

## Application setup

After migrations, grant the non-owner application role:

- `USAGE` on the application schema.
- `SELECT, INSERT, UPDATE, DELETE` on the session, asset, job, upload lease, audit, and worker heartbeat tables.

Keep the DSN in a secret manager or environment variable. Never commit credentials. The CI workflow provisions a disposable PostgreSQL 16 service and uses a separate non-superuser role to test RLS.

## Repository behavior

- Idempotency is enforced by a unique `(tenant_id, idempotency_key)` constraint.
- Session transitions use state compare-and-swap.
- Lease claims use `SELECT ... FOR UPDATE` and an expiring owner token.
- Asset writes are idempotent for identical JSON payloads, including concurrent duplicate submissions.
- Durable jobs use atomic `SKIP LOCKED` claims, expiring leases, stale-owner fencing, bounded retries, and dead-letter terminalization.
- Go API and Python worker transitions use the same session-first row-lock order; queue-owned sessions are excluded from legacy recovery scans.
- Recovery and reconciliation list methods require a tenant ID and remain under RLS.
- Every connection is currently opened per operation. Add a bounded connection pool only after measuring real deployment load.

SQLite remains the zero-service local adapter. PostgreSQL is the intended multi-node metadata backend; the local filesystem object store remains single-node only.


## Retrieval entity filter read path (migration 0022)

Migration 0022 adds a composite latest-extraction lookup index over tenant, transcript, immutable revision, creation time and extraction ID. It grants the application role the `SELECT` privileges needed to read completed structured extractions and active retrieval generations. The existing forced tenant RLS policies remain unchanged; the migration does not broaden extraction write privileges or disable row-level security.

The retrieval SQL matches the latest completed extraction for the exact tenant/transcript/revision and then matches an entity claim's `evidence.segment_id` to the candidate transcript segment. This keeps the entity filter at segment granularity and preserves the same tenant boundary for lexical-only and vector search.

## Upload leases and audit events (migration 0004)

Migration 0004 adds tenant-scoped upload leases and immutable audit events. Upload leases fence concurrent upload attempts and prevent finalization or cleanup while a transfer is active. The API reserves a lease before reading the request body and releases it after the transfer handler exits; crashed handlers leave an expiring lease that reconciliation respects.

Audit events record session creation/state transitions, upload start/finish, queueing, cancellation, cleanup, and retention deletion. Events are tenant-scoped with forced RLS and contain only lifecycle metadata, never media bytes, bearer tokens, or private storage references. The application role requires CRUD privileges on both new tables.

## Provider erasure ledger (migration 0014)

Migration 0014 adds `ingestion_erasures`, a tenant-scoped durable erasure queue with per-session and idempotency uniqueness, retry availability, expiring worker leases, attempt counts, and a completion timestamp. Forced RLS applies the same `voxpipe.tenant_id` transaction context. The non-owner application role requires `SELECT, INSERT, UPDATE, DELETE` on this table. The Go API accepts and polls requests; the tenant-scoped Python reconciler claims work with `FOR UPDATE SKIP LOCKED`, verifies object absence, and deletes asset metadata. A request remains pending through transient failures; only a verified active-store cleanup can be marked completed.

## Worker liveness (migration 0013)

Migration 0013 adds `ingestion_worker_heartbeats`, a tenant-scoped process-liveness journal with forced RLS. The application role receives only tenant-context CRUD access through the same `voxpipe.tenant_id` transaction setting as the durable job queue.

The Python worker registers one row per authorized tenant, refreshes it every 15 seconds from a supervisor thread independent of job processing and job-lease renewal, and marks it stopped during graceful shutdown. Rows older than seven days are pruned when a worker registers. A missing heartbeat is not inferred as healthy: the operations summary classifies rows older than 45 seconds as stale.

The table records only worker UUID, state, and bounded timestamps. The operations API returns aggregate counts and busy age only; it never returns worker IDs or tenant identifiers. See [worker heartbeat semantics](worker-heartbeats.md).


## Structured extraction and workflow journal (migrations 0007–0008)

Migration 0007 creates append-only `structured_extractions`, keyed by tenant/extraction ID and tenant/idempotency key, with a composite foreign key to the exact immutable transcript revision and asset. Forced RLS uses the same transaction-local `voxpipe.tenant_id` context. The application role receives `SELECT, INSERT, DELETE` only; the worker uses insert-or-read idempotency and does not update an existing extraction result.

Migration 0008 creates the tenant-scoped `workflow_runs` and `workflow_steps` journal with forced RLS, unique tenant/idempotency constraints, bounded attempts, leases, and claim/recovery indexes. The application role requires `SELECT, INSERT, UPDATE` on these two tables. The Go Consumer API atomically creates the deterministic workflow and reference-only step payload; the Python worker claims and executes it under the same tenant context. The journal stores asset/transcript UUIDs, revision and idempotency metadata only—never transcript text, model output or provider credentials.

The extraction worker separately reads `transcripts`, `transcript_segments` and `transcript_words` using explicit tenant predicates and forced RLS, then writes the append-only structured result with source-evidence and model/prompt provenance. Request and result-read events are recorded in `ingestion_audit_events` with source asset, actor reference, revision and outcome only; transcript text and result payloads are not copied into audit metadata.

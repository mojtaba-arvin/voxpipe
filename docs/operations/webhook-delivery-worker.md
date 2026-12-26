# Webhook delivery worker

The outbound webhook dispatcher is a separate, opt-in Go process. It is not started by the default Compose profile.

## Required configuration

- `VOXPIPE_DATABASE_DSN`: PostgreSQL application-role DSN (`voxpipe_app`); never use the database owner or a `BYPASSRLS` role.
- `VOXPIPE_WEBHOOK_ENCRYPTION_KEY`: base64-encoded 32-byte key, identical to the API's secret-encryption key.
- `VOXPIPE_WEBHOOK_WORKER_TENANT_IDS`: comma-separated, explicit UUID allowlist. The worker refuses an empty, malformed or duplicate allowlist; it never enumerates tenants globally.
- `VOXPIPE_WEBHOOK_WORKER_POLL_INTERVAL_SECONDS`: optional, 0.1–30 seconds (default 1).
- `VOXPIPE_WEBHOOK_WORKER_LEASE_SECONDS`: optional, 5–120 seconds (default 45; hard maximum 120).
- `VOXPIPE_WEBHOOK_DELIVERY_RETENTION_DAYS`: optional, 1–3650 days (default 90). The worker prunes only terminal succeeded, dead-letter and cancelled deliveries older than this window; pending and leased work is never pruned. Attempt history is removed with its parent delivery.

Use the same encryption key for the API and worker. Keep it in the deployment secret manager; do not put it in source control, Issues, command output or Compose files. The worker requires the schema migration through `0024_create_webhook_delivery_outbox.sql`.

## Local Compose

Set the database password, encryption key and tenant allowlist in the local environment, then opt in explicitly:

```sh
docker compose --profile webhooks up --build webhook-worker
```

The `webhooks` profile builds `Dockerfile.webhook-worker` and runs the dispatcher as UID/GID 10001. The health check verifies PostgreSQL readiness. A missing key or tenant allowlist causes the worker process to exit rather than silently run without delivery scope.

## Direct Go execution

```sh
VOXPIPE_DATABASE_DSN='postgresql://voxpipe_app:…@localhost:5432/voxpipe_dev' \
VOXPIPE_WEBHOOK_ENCRYPTION_KEY='[base64-encoded-32-byte-key]' \
VOXPIPE_WEBHOOK_WORKER_TENANT_IDS='[tenant-uuid]' \
go run ./cmd/voxpipe-webhook-worker
```

## Delivery and recovery guarantees

- Audit-event insertion and matching outbox fan-out commit atomically.
- Each claim is tenant-scoped and lease-fenced; workers use `SKIP LOCKED` to avoid concurrent claims.
- Delivery is at-least-once, not exactly-once. A worker crash after remote acceptance but before completion can lead to another callback; receivers must deduplicate with the stable event/delivery identity and `Idempotency-Key`.
- Retry budgets are bounded, backoff is capped and jittered, and `Retry-After` is honored within the cap.
- Terminal failures retain sanitized reason codes and immutable attempt history. Authorized tenant replay starts a new audited cycle.

The repository CI suite exercises the worker, PostgreSQL outbox, lease/retry/dead-letter/replay behavior and tenant isolation. CI evidence is software correctness evidence only; it is not a production-capacity or deployment-acceptance claim.

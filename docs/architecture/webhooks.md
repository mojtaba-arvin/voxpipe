# Tenant-scoped webhooks

VoxPipe exposes tenant-scoped webhook subscription management, safe polling fallback, a synthetic delivery-test endpoint and durable outbound delivery with retry/dead-letter recovery. Delivery intent and attempt history are persisted in PostgreSQL; an opt-in tenant-scoped worker dispatches callbacks.

## Configuration

Set `VOXPIPE_WEBHOOK_ENCRYPTION_KEY` in the API process secret store to the Base64 encoding of exactly 32 random bytes:

```sh
openssl rand -base64 32
```

The service uses AES-256-GCM to encrypt subscription secrets before persistence. Without this setting, webhook reads remain available but create, rotate and delivery-test operations fail closed. Never commit the key or place it in logs. Rotating this master encryption key requires decrypting and re-encrypting every current and previous subscription secret as a controlled migration; replacing the environment value alone makes stored secrets unreadable.

## API and scopes

- `POST /v1/webhook-subscriptions` — `webhook:write`; creates a subscription and returns its secret exactly once.
- `GET /v1/webhook-subscriptions` and `GET /v1/webhook-subscriptions/{subscription_id}` — `webhook:read`; return public metadata only.
- `PUT /v1/webhook-subscriptions/{subscription_id}` — `webhook:write`; replaces the endpoint, event filters and enabled state.
- `POST /v1/webhook-subscriptions/{subscription_id}/rotate-secret` — `webhook:write`; returns a new secret once and retains the previous key for a five-minute overlap.
- `DELETE /v1/webhook-subscriptions/{subscription_id}` — `webhook:write`; soft-deletes the subscription.
- `GET /v1/webhook-subscriptions/{subscription_id}/events` — `webhook:read`; polling fallback over tenant-scoped, allowlisted audit events.
- `POST /v1/webhook-subscriptions/{subscription_id}/test` — `webhook:write`; sends a synthetic `webhook.test` event without customer data.

Tenant identity is always derived from the verified bearer principal. No request accepts a tenant ID. PostgreSQL row-level security is enabled and forced for `webhook_subscriptions`; every store operation opens a tenant-scoped transaction. A tenant can have at most 20 active subscriptions, each with 1–10 unique allowlisted event types.

Supported subscription event types are:

- `asset.erasure_requested`, `asset.erasure_completed`, `asset.retention_deleted`
- `conversation.timeline.read`, `conversation.timing_annotations.read`
- `evidence.excerpt.prepared`, `evidence.excerpt.streamed`, `evidence.resolve`
- `ingestion.cancelled`, `ingestion.created`, `ingestion.queued`, `ingestion.state_transition`
- `speech.assessment.read`, `structured_extraction.read`, `structured_extraction.request`, `transcript.result.read`

The synthetic `webhook.test` type is not subscribable. Polling returns a versioned envelope with an opaque cursor over `(occurred_at,event_id)`; the initial page starts 24 hours back, cursors older than 90 days are rejected, and page size is bounded to 1–100. The event metadata is re-sanitized before response. Transcript text, audio bytes, storage paths, credentials and provider secrets are not part of this event contract.

## Signature and canonicalization

Each outbound request carries:

- `X-VoxPipe-Timestamp`: Unix seconds.
- `X-VoxPipe-Signature`: `v1=<lowercase hex HMAC-SHA256>`.
- `X-VoxPipe-Key-Id`: subscription key identifier.
- `X-VoxPipe-Event-Id`: the body event UUID.
- `X-VoxPipe-Event-Type`: the body event type.
- `X-VoxPipe-Delivery-Id`: the body delivery UUID.
- `Idempotency-Key`: the same stable delivery UUID, unchanged across retry attempts and replay cycles.

The signed message is the ASCII timestamp, a literal period, then the canonical body bytes:

```text
<unix-timestamp>.<canonical-json>
```

Canonical JSON is UTF-8 compact JSON with object keys sorted lexicographically at every level, standard JSON escaping, HTML escaping disabled, and no trailing newline. The implementation uses Go's `encoding/json` encoder with `SetEscapeHTML(false)`; the event schema deliberately limits metadata to bounded scalar values. The HMAC key is the subscription secret. Consumers must compare the signature in constant time and also compare the event ID/type headers with the body. When `delivery_id` is present, compare it with `X-VoxPipe-Delivery-Id` and `Idempotency-Key`; atomically deduplicate by the pair `event_id` + `delivery_id` (and retain the delivery idempotency key for the receiver's side-effect boundary).

A fixed test vector (not a production secret) is used by the repository's signature tests:

```text
secret:    0123456789abcdef0123456789abcdef
timestamp: 1800000000
body:      {"delivery_id":"22222222-2222-4222-8222-222222222222","event_id":"11111111-1111-4111-8111-111111111111","event_type":"ingestion.created","occurred_at":"2026-12-26T10:00:00Z","schema_version":"1.1.0"}
signature: v1=b10b8a4d8dbffc5f57eaa0f612b4383782a3cec642b03181c789fd7e5206ca28
```

## Schema compatibility

The current durable-delivery envelope is `schema_version: 1.1.0`; polling and previously persisted events may still use `1.0.0`. Version `1.1.0` adds the stable `delivery_id` required to bind the signed event body to `X-VoxPipe-Delivery-Id` and `Idempotency-Key`. Within major version 1, existing field names, types and meanings remain stable. Consumers should accept both documented minor versions and ignore unknown optional fields. A subscription receives only its explicitly selected event types. Removing/renaming a field, changing a field type or changing event semantics requires a new major schema version and a new versioned contract file; no breaking change is silently introduced within 1.x.

The timestamp must be within ±5 minutes of the receiver's clock. Consumers must atomically claim each delivery identity in a durable TTL store (for example Redis `SET key value NX EX`) and retain claims for at least the replay window. For legacy events without `delivery_id`, use `event_id`; for outbound deliveries, use `event_id:delivery_id`. Retries preserve both IDs, allowing the receiver to recognize duplicate callbacks. Timestamp verification alone is not replay protection.

### Consumer verification example

Select the current or still-valid previous secret using `X-VoxPipe-Key-Id`, then verify the exact canonical body and atomically claim the event ID. The following Go example shows the wire contract; `ReplayGuard.Claim` must be implemented with a durable atomic insert/SET-NX operation.

```go
type ReplayGuard interface {
    Claim(ctx context.Context, eventID string, expiresAt time.Time) (bool, error)
}

func canonicalWebhookJSON(event map[string]any) ([]byte, error) {
    var buffer bytes.Buffer
    encoder := json.NewEncoder(&buffer)
    encoder.SetEscapeHTML(false)
    if err := encoder.Encode(event); err != nil {
        return nil, err
    }
    return bytes.TrimSuffix(buffer.Bytes(), []byte("\n")), nil
}

func verifyVoxPipeDelivery(
    ctx context.Context,
    event map[string]any,
    secret []byte,
    timestampHeader, signatureHeader, eventIDHeader, eventTypeHeader, deliveryIDHeader, idempotencyKeyHeader string,
    now time.Time,
    replay ReplayGuard,
) error {
    timestamp, err := strconv.ParseInt(timestampHeader, 10, 64)
    if err != nil {
        return errors.New("invalid webhook timestamp")
    }
    sentAt := time.Unix(timestamp, 0)
    if sentAt.Before(now.Add(-5*time.Minute)) || sentAt.After(now.Add(5*time.Minute)) {
        return errors.New("stale or future webhook timestamp")
    }
    eventID, _ := event["event_id"].(string)
    eventType, _ := event["event_type"].(string)
    if eventID == "" || eventID != eventIDHeader || eventType == "" || eventType != eventTypeHeader {
        return errors.New("webhook headers do not match the body")
    }
    deliveryID, _ := event["delivery_id"].(string)
    if deliveryID != "" && (deliveryID != deliveryIDHeader || deliveryID != idempotencyKeyHeader) {
        return errors.New("webhook delivery headers do not match the body")
    }
    if deliveryID == "" && (deliveryIDHeader != "" || idempotencyKeyHeader != "") {
        return errors.New("unexpected webhook delivery headers")
    }
    canonical, err := canonicalWebhookJSON(event)
    if err != nil {
        return err
    }
    mac := hmac.New(sha256.New, secret)
    _, _ = mac.Write([]byte(timestampHeader + "."))
    _, _ = mac.Write(canonical)
    expected := []byte("v1=" + hex.EncodeToString(mac.Sum(nil)))
    if subtle.ConstantTimeCompare(expected, []byte(signatureHeader)) != 1 {
        return errors.New("invalid webhook signature")
    }
    replayKey := eventID
    if deliveryID != "" {
        replayKey = eventID + ":" + deliveryID
    }
    claimed, err := replay.Claim(ctx, replayKey, now.Add(5*time.Minute))
    if err != nil {
        return err
    }
    if !claimed {
        return errors.New("webhook event replay")
    }
    return nil
}
```

The example requires the standard-library packages `bytes`, `context`, `crypto/hmac`, `crypto/sha256`, `crypto/subtle`, `encoding/hex`, `encoding/json`, `errors`, `strconv` and `time`. Decode JSON with `json.Decoder.UseNumber()` when preserving integer values matters. Return a 2xx response only after the replay guard has durably claimed the event ID and the application has accepted the event.

A new secret is returned only by create/rotate. The previous key ID and secret remain valid for five minutes after rotation; new sends use the new key ID. Consumers should remove the previous key after `previous_key_valid_until`.

## Destination security

Creation/update and every send enforce the same destination policy:

- HTTPS only, port 443 only, no userinfo and no fragment.
- Reject local/reserved hostnames, metadata names, private, loopback, link-local, multicast, unspecified, documentation, benchmarking, shared-address and other special-use IP ranges.
- Resolve the hostname before each delivery. Reject the entire answer set if any address is not globally routable.
- Pin one of the validated IPs in the HTTP transport while preserving the original hostname for TLS SNI and certificate verification.
- Disable proxy use and redirects. A 3xx response is treated as a failed delivery; the client never follows a redirect to another host.

The test endpoint returns only the subscription ID, synthetic event ID, accepted status and destination HTTP status. It never returns the event body, decrypted secret or remote response body. Test delivery failures are reported with a generic error; destination response bodies are discarded.

## Durable delivery lifecycle

Audit-event insertion and matching subscription fan-out write the delivery outbox in the same PostgreSQL transaction. The outbox stores tenant, event and subscription identifiers; the worker reloads sanitized event data and the encrypted subscription secret under forced tenant RLS. A bounded lease plus `FOR UPDATE SKIP LOCKED` permits multiple workers without duplicate concurrent claims. A worker that loses its lease cannot complete the attempt. Delivery is at-least-once: a process crash after a receiver accepts a callback but before the completion transaction commits can cause a retry, so receivers must deduplicate using the stable event/delivery identity.

Retryable network errors, HTTP 408, 425, 429 and 5xx responses use capped exponential backoff with bounded jitter and honor a capped `Retry-After` lower bound. Permanent destination/4xx failures and exhausted retry budgets enter a recoverable `dead_letter` state with sanitized reason codes. Attempt history is immutable across retry and replay cycles. Replay is tenant-authorized, only accepts dead-letter deliveries on enabled subscriptions, starts a new audited cycle and retains the stable delivery ID.

Authenticated endpoints expose delivery history and replay:

- `GET /v1/webhook-subscriptions/{subscription_id}/deliveries` (`webhook:read`)
- `GET /v1/webhook-subscriptions/{subscription_id}/deliveries/{delivery_id}` (`webhook:read`)
- `POST /v1/webhook-subscriptions/{subscription_id}/deliveries/{delivery_id}/replay` (`webhook:write`)

Operational summary metrics include pending depth, oldest pending age, active leases, retry count and terminal dead-letter count. These are aggregate-only and tenant-scoped. The opt-in process, configuration and Compose profile are documented in [Webhook delivery worker operations](../operations/webhook-delivery-worker.md).

## Polling fallback

Polling remains available over the tenant's sanitized audit-event stream and respects the subscription's event-type filter. Consumers should persist the opaque cursor and deduplicate by `event_id`. Polling is a separate fallback; it does not replace the durable outbound delivery queue.

## Contract files

- `contracts/openapi/webhooks.v1.yaml` — OpenAPI 3.1 subscription, polling, delivery history, replay and test endpoints.
- `contracts/schemas/webhook-event.v1.schema.json` — versioned event envelope.
- `contracts/examples/webhook-event.valid.json` — canonical polling-event fixture.

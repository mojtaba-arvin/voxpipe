# Signed Webhook Security Contract

## Signature format

The canonical event body is UTF-8 JSON with sorted object keys, compact separators, Unicode preserved, and non-finite numbers rejected. The signature is HMAC-SHA256 over the ASCII Unix timestamp, a literal period, and those canonical bytes:

- Timestamp header: Unix seconds.
- Signature header: v1=<lowercase hex digest>.
- Verification: constant-time comparison and a default five-minute replay window.
- Key rotation: each subscription stores a key identifier and one active secret; rotation creates a new key ID, permits a bounded overlap window for the previous key, then retires it. Secret material is returned only at creation/rotation and never on read or in logs.

Event IDs and delivery IDs are distinct. Consumers should deduplicate by delivery ID and event ID; timestamp verification alone is not a deduplication mechanism.

## Destination policy

Subscription creation and every delivery must validate the destination. Only HTTPS on port 443 is accepted. Reject userinfo, fragments, local/reserved hostnames, metadata names, IP literals that are not globally routable, and any DNS answer that is private, loopback, link-local, multicast, reserved or unspecified. Mixed public/private DNS answers are rejected.

Validation alone does not prevent DNS rebinding. The delivery transport must pin a validated address for the connection, retain the original hostname for TLS SNI and certificate verification, and disable redirects. Re-resolve and revalidate before each delivery attempt; never follow a redirect to a new host.

## Tenant and event boundaries

Subscription CRUD, delivery test, and polling fallback are tenant-scoped using the authenticated principal, never a caller-supplied tenant ID. Event type filters are allowlisted and versioned. Secret values, raw audio, transcript content, internal storage paths, and provider credentials must not appear in routine event payloads or operational logs.

## Implementation boundary

The current change provides pure signature and destination-validation primitives with synthetic tests. Subscription persistence, authenticated CRUD, delivery test endpoint, event filtering, audit records, and a redirect-disabled pinned-IP delivery client remain required before Issue #616 can close.

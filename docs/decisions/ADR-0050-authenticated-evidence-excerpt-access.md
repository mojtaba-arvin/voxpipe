# ADR-0050: Authenticated bounded evidence excerpt access

- Status: Accepted
- Date: 2026-12-23
- Extends: ADR-0044, ADR-0045 and ADR-0046

## Context

The evidence-resolution API returns a canonical, immutable transcript reference and source time range, but callers also need a safe way to inspect a short source-audio excerpt. Exposing object keys, signed URLs, provider URLs or filesystem paths would bypass tenant authorization, retention and erasure boundaries. Reusing the API staging identity for durable reads would violate ADR-0046.

## Decision

1. Add `POST /v1/evidence/excerpt`, gated by the separate `evidence:excerpt:read` scope. The tenant is always derived from the verified principal; the request accepts only an `EvidenceReference`, bounded padding and `wav`/ `mp3` output format.
2. Stream excerpt bytes directly. Do not issue signed/public URLs, redirects or caller-selected storage locations.
3. Enforce an atomic per-tenant minute budget, global concurrency bound, source byte limit, excerpt duration/padding limit, output byte limit and explicit codec/container allowlists before storage reads or transcoding. Verify actual source size and SHA-256 against tenant-scoped asset metadata.
4. Use a dedicated S3 API audio-read identity with `s3:GetObject` only on `tenant/*`. The API staging identity remains restricted to `staging/v1/*`; the worker remains responsible for durable writes and deletes. With SSE-KMS, the audio-read identity receives `kms:Decrypt` only on the configured media key. Local deployments mount the durable object root read-only into the API.
5. Acquire shared tenant, session and asset advisory locks for the full excerpt operation, including response streaming. Erasure requests acquire tenant-shared then session/asset-exclusive advisory locks before row locks; retention workers use the corresponding lock hierarchy. Active legal holds are preservation controls and do not independently deny an otherwise authorized read.
6. Run FFmpeg without inherited application credentials, with local-file-only protocol access, an allowlisted demuxer, one thread and bounded output. Audit only actor/revision/format/duration/size metadata; never log quotes, transcript content, storage locators, raw audio or credentials.

Default limits are 100 MiB source, 15 seconds excerpt, 1 second padding per side, 1 MiB output, 20 requests per tenant per minute, one concurrent excerpt and a 60-second processing deadline. Deployments may tighten or raise limits only within the hard configuration bounds.

## Consequences

- Evidence excerpt access is independently authorized from transcript resolution and cannot be inferred from `transcript:read`.
- S3 deployments provision one additional read-only runtime identity; staging and worker IAM boundaries remain unchanged.
- Excerpt processing consumes bounded CPU, temporary disk and one PostgreSQL connection while holding advisory locks. The response is non-cacheable and no permanent URL is created.
- A source that is expired, erased, deleting, missing, digest-mismatched or inaccessible fails closed. The excerpt path does not override erasure or retention state.
- The API image includes FFmpeg. Local Compose mounts the object volume read-only; S3 Compose uses the dedicated audio-read credentials.

## Validation

The acceptance evidence is tracked in issue #623: PostgreSQL budget/RLS and read-vs-erasure concurrency tests; local and S3 reader tests; bounded FFmpeg tests; handler authorization/error/header tests; and disposable Silo policy tests proving the distinct runtime identity boundaries.

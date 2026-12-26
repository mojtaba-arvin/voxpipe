# SDK generation and conformance

## Supported language

Go is the first and only generated SDK. The selection is based on the public GHif integration, which exercises ingestion, status/result retrieval and erasure from a separate Go repository. The Python CLI is a first-party operator surface, not evidence for a Python SDK. TypeScript/JavaScript has no demonstrated public consumer and is deferred. See [ADR-0052](../decisions/ADR-0052-sdk-strategy.md).

## Contract inputs and generated boundary

- Consumer API: contracts/openapi/ingestion.v1.yaml, version 1.9.0.
- Webhook API: contracts/openapi/webhooks.v1.yaml, version 1.0.0.
- Generator: oapi-codegen v2.8.0.
- Runtime: github.com/oapi-codegen/runtime v1.8.0.
- Generated packages: sdk/go/generated/ingestion and sdk/go/generated/webhooks.

Generated files are committed, deterministic and never hand-edited. Run make sdk-go-generate to refresh them. Run make sdk-go-check-generated to generate into a temporary directory and compare with the committed output. The check is read-only and fails on drift.

## Handwritten boundary

Handwritten SDK code may add ergonomics but must not redefine wire models. It owns:

- bearer-token sourcing and request authentication;
- context cancellation and bounded request timeouts;
- typed mapping of the documented API error envelope;
- retry eligibility and bounded Retry-After handling;
- stable idempotency keys across attempts;
- pagination/wait helpers that preserve server cursors and revisions;
- examples and conformance tests.

Tenant identity is always derived from the authenticated principal. There is no client option or request field for selecting another tenant. The SDK must not select providers/models, upload raw transcript/audio to logs, or expose secrets after creation.

## Retry and idempotency contract

Retry network failures and HTTP 408, 425, 429, 500, 502, 503 or 504 only when the operation is safe to repeat. GET/HEAD/OPTIONS are safe reads. A POST is retryable only when the API contract declares it idempotent or the request carries the same Idempotency-Key on every attempt. Do not retry validation, authentication, authorization, not-found, conflict or other non-transient 4xx responses. Respect Retry-After but cap attempts and delay. Never generate a new idempotency key during a retry.

## Typed errors

Expose a stable SDK error type with HTTP status, server error code/message and a parsed Retry-After delay capped at 30 seconds. Preserve the server's status/code; do not turn authorization or validation failures into generic retryable errors. Error strings and logs must exclude credentials, secret material and request/response payloads.

## Versioning and compatibility

The `/v1` URL is the wire-compatibility boundary. OpenAPI `info.version` follows SemVer for contract revisions: patch clarifications, minor backward-compatible additions, and major breaking changes. Breaking changes to required request fields, response semantics, authentication scopes, the flat `{code,message}` error body, idempotency guarantees or cursor behavior require a new URL major version and migration guidance.

The generated Go client ships with the VoxPipe repository, not as an independently versioned module. Consumers pin a repository tag or commit. Generated Go source may change for an additive wire-compatible API revision; release notes must identify those source-level changes. A separate SDK release train or another language SDK requires demonstrated external consumer demand and a new ADR.

## Shared conformance suite

The language-neutral manifest under sdk/conformance is the compatibility contract for every supported SDK. It covers:

- bearer authentication and tenant identity boundaries;
- representative request/response bodies and status codes;
- idempotency header preservation;
- transient versus non-retryable failures and Retry-After;
- typed error mapping;
- pagination cursor/revision preservation;
- ingestion, transcript, extraction, evidence and search workflows.

The Go implementation runs these cases against local httptest servers. A future language SDK must consume the same fixtures rather than re-authoring semantically different examples.

## Examples and distribution

The complete workflow examples use local/test API configuration and deterministic fixtures; they do not require paid ASR/LLM credentials or production secrets. The package is source-distributed as github.com/mojtaba-arvin/voxpipe/sdk/go in the existing Go module. There is no independent SDK release or PyPI publication in this decision.

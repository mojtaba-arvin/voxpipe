# ADR-0052: Evidence-based SDK selection and Go client generation

- **Status:** Accepted
- **Date:** 2026-12-26
- **Related:** Issues #604/#615; ADR-0048; ADR-0049; the Consumer API OpenAPI contract

## Context

VoxPipe has one independently maintained public consumer with concrete integration code: GHif. Its Go implementation calls VoxPipe ingestion creation/status/result and erasure APIs and carries request/response tests in mojtaba-arvin/ghif/internal/processing/voxpipe.go, voxpipe_result.go, voxpipe_erasure.go and related tests. This is direct Go integration evidence, not an inferred preference.

The repository's Python CLI is a first-party operator interface. It does not establish demand for a separately versioned Python SDK. No public TypeScript/JavaScript consumer integration was found. Maintaining three SDKs without consumer evidence would multiply contract, release and security maintenance.

## Decision

1. **Go is the only initial generated SDK.** Its language selection is justified by the public GHif integration. Do not add Python or TypeScript SDKs until a separate public consumer demonstrates a concrete need and a maintainer can own the additional surface.
2. **OpenAPI is the source of truth.** Generate the Go HTTP client and models from contracts/openapi/ingestion.v1.yaml (Consumer API 1.9.0) and contracts/openapi/webhooks.v1.yaml (Webhook API 1.0.0).
3. **Pin generation.** Use oapi-codegen v2.8.0 and github.com/oapi-codegen/runtime v1.8.0. Commit generated files under sdk/go/generated/{ingestion,webhooks}. Regeneration is exposed by make sdk-go-generate; make sdk-go-check-generated generates into a temporary directory and fails on drift without modifying tracked files.
4. **Keep a strict generated/manual boundary.** Generated files are never hand-edited. Handwritten code under sdk/go owns token sourcing, bearer injection, timeouts, safe retry policy, idempotency context, typed API errors, pagination helpers and ergonomic examples. It must not duplicate or silently diverge from OpenAPI wire models.
5. **Use one language-neutral conformance contract.** Shared request/response fixtures and expected HTTP semantics live under sdk/conformance. Every future SDK must pass the same cases for authentication, tenant isolation boundaries, idempotency, error mapping, retry eligibility, pagination and representative capability workflows.
6. **Keep the SDK source-distributed.** The import path is github.com/mojtaba-arvin/voxpipe/sdk/go, within the existing Go module. This ADR does not create an independent package release or alter ADR-0048. Python CLI and MCP remain thin first-party clients of the same Consumer API.

## Client behavior

- Tenant identity is derived from the verified bearer principal. SDK callers cannot set a tenant ID.
- Default request timeout is bounded and caller contexts can shorten/cancel requests.
- Retry only safe reads and operations explicitly marked safe/idempotent. Retryable statuses are 408, 425, 429, 500, 502, 503 and 504; honor a bounded Retry-After. A POST without an idempotency key or explicit safe-operation contract is not retried.
- The Idempotency-Key for ingestion creation is stable across retries and is never generated anew per attempt.
- Map the documented error envelope into a typed error carrying status, code, message and a parsed, 30-second-capped Retry-After delay. Never include bearer tokens, webhook secrets, raw audio, transcripts or full request bodies in error strings or logs.
- Pagination helpers preserve server cursors/revisions and never synthesize tenant identity or cross a caller-supplied tenant boundary.
- Examples use local/test configuration and fixtures; no paid provider credentials or production secrets are required.

## Compatibility and versioning

- The URL major version (currently `/v1`) is the wire-compatibility boundary. OpenAPI `info.version` uses Semantic Versioning for the contract revision: patch releases clarify or correct the contract without changing wire behavior; minor releases add backward-compatible operations or optional fields; major releases signal breaking wire changes.
- Changes to required request fields, response meaning or shape, authentication scopes, the flat error schema, idempotency guarantees, or cursor semantics are breaking and require a new URL major version plus migration guidance.
- The Go client is generated from the exact versioned OpenAPI contract and ships with the VoxPipe repository. It has no independent module release train or SDK tags; consumers pin a VoxPipe repository release or commit. Additive wire-compatible contract changes can still alter generated Go source types, so source-level changes must be called out in release notes.
- A separately versioned Go module or another language SDK requires demonstrated external consumer demand and a new ADR before publication.

## Consequences

- GHif is a demonstrated Go consumer and a natural future adopter, but this repository change does not modify the GHif repository.
- API contract changes that alter generated types or behavior are caught by generation drift and shared conformance tests.
- Python and TypeScript remain deferred, not silently unsupported forever; new language support requires public consumer evidence and explicit maintenance ownership.
- The SDK does not own provider/model selection, ingestion orchestration, tenant identity or product-level recording-library behavior.

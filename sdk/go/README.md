# VoxPipe Go SDK

The Go SDK is the first generated client selected by [ADR-0052](../../docs/decisions/ADR-0052-sdk-strategy.md), based on the public Go integration in [GHif](https://github.com/mojtaba-arvin/ghif).

Import path: github.com/mojtaba-arvin/voxpipe/sdk/go

The SDK is source-distributed in the existing VoxPipe Go module; this work does not publish a separate module or release. The generated API surface is derived from the pinned Consumer API and Webhook API contracts. Generated files under generated/ must not be edited manually.

## Regenerate and verify

From the repository root:

- make sdk-go-generate
- make sdk-go-check-generated
- go test ./sdk/go/...

The generator is pinned to oapi-codegen v2.9.0; the generated client runtime is pinned to github.com/oapi-codegen/runtime v1.9.0 in the root go.mod to preserve the repository's Go 1.25 minimum. The drift check generates into a temporary directory and does not modify the working tree.

## Client behavior

The handwritten facade provides bearer-token injection, request timeouts, context cancellation, typed API errors, bounded retries and idempotency helpers. Tenant identity comes only from the verified bearer token; callers cannot set a tenant ID. Side-effecting POSTs are not retried unless the API contract explicitly marks them safe or the caller supplies the same idempotency key for all attempts.

## Examples

The complete consumer workflow examples cover ingestion, transcript retrieval, structured extraction, evidence resolution and search against local/test configuration. They use deterministic fixtures and do not require paid provider credentials or production secrets.

See [SDK generation and conformance](../../docs/architecture/sdk-conformance.md) for the shared compatibility contract.

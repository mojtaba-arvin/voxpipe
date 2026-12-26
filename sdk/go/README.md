# VoxPipe Go SDK

The Go SDK is the first generated client selected by [ADR-0052](../../docs/decisions/ADR-0052-sdk-strategy.md), based on the maintained public Go integration in [GHif](https://github.com/mojtaba-arvin/ghif).

Import path: `github.com/mojtaba-arvin/voxpipe/sdk/go`.

The SDK is source-distributed in the existing VoxPipe Go module; no separate module or release is published. Generated HTTP clients and models live under `generated/` and are derived from the versioned Consumer API and Webhook API OpenAPI contracts. Do not edit generated files manually.

## Generate and verify

From the repository root:

- `make sdk-go-generate`
- `make sdk-go-check-generated`
- `go test ./sdk/go/...`

The generator is pinned to oapi-codegen v2.8.0 and the generated runtime to `github.com/oapi-codegen/runtime v1.8.0`, preserving the repository's Go 1.25 minimum. The drift check generates into a temporary directory and does not modify the working tree.

## Shared transport

Use `voxpipe.NewHTTPClient(tokenSource, voxpipe.DefaultRetryPolicy())` as the HTTP doer passed to the generated client. The transport:

- injects bearer credentials from a caller-supplied `TokenSource`; it never accepts tenant IDs as an authorization input;
- applies a bounded 30-second default request timeout (override with `RetryPolicy.Timeout` and/or a shorter request context);
- retries transient network/HTTP failures only for safe HTTP methods or POST requests carrying the same `Idempotency-Key`;
- caps attempts and delay, honors a bounded `Retry-After`, and does not retry unsafe POSTs;
- exposes `APIErrorFromResponse` for the versioned `{error:{code,message,request_id}}` envelope without logging request/response payloads;
- provides `WalkCursorPages` with repeated/missing cursor detection and a finite page budget.

The transport does not select a tenant, provider, model, or product policy. Tenant identity remains derived from the verified bearer principal on the server.

## Examples and conformance

The complete local/test HTTP workflow—ingestion, transcript retrieval, extraction, evidence resolution and search—is documented in [the Consumer API example](../../contracts/examples/consumer-api.md). It requires no paid provider credentials or production secrets. The language-neutral cases and fixtures are under [sdk/conformance](../conformance/manifest.json); Go transport behavior is exercised with deterministic `httptest` servers.

See [SDK generation and conformance](../../docs/architecture/sdk-conformance.md) and [ADR-0052](../../docs/decisions/ADR-0052-sdk-strategy.md).

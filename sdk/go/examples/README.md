# Go SDK local/test workflow

This is an executable outline for a local VoxPipe API. It uses a token issued for a disposable test tenant; it does not set a tenant ID in any request.

```go
tokenSource := voxpipe.TokenSourceFunc(func(context.Context) (string, error) {
    return os.Getenv("VOXPIPE_API_TOKEN"), nil
})
policy := voxpipe.DefaultRetryPolicy()
policy.Timeout = 2 * time.Minute
httpClient := voxpipe.NewHTTPClient(tokenSource, policy)

// Pass httpClient to the generated ingestion or webhook client's HTTP-doer
// option. Keep the generated OpenAPI models as the request/response source.
```

The versioned end-to-end sequence and exact request bodies are maintained once in [contracts/examples/consumer-api.md](../../../contracts/examples/consumer-api.md):

1. Create an ingestion with a stable `Idempotency-Key`, then upload and finalize the asset.
2. Poll the tenant-scoped ingestion status and retrieve the immutable transcript revision.
3. Request and retrieve structured extraction for that revision.
4. Resolve the returned evidence reference and request a bounded audio excerpt.
5. Search transcript content and use the evidence references returned by search.

Use `APIErrorFromResponse` to map a generated response's error body to a typed `*voxpipe.APIError`. Use `WalkCursorPages` for cursor-paginated endpoints; it rejects cursor loops and unbounded traversal.

Run against local Compose/test configuration. Hosted providers remain opt-in and are not needed for this example.

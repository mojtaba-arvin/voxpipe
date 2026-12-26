# Go SDK local/test workflow

This example uses a local VoxPipe API and a token issued for a disposable test tenant. It does not set a tenant ID in any request.

```go
package example

import (
    "context"
    "fmt"
    "os"
    "time"

    voxpipe "github.com/mojtaba-arvin/voxpipe/sdk/go"
    ingestiongen "github.com/mojtaba-arvin/voxpipe/sdk/go/generated/ingestion"
)

func searchTranscript(ctx context.Context) error {
    tokenSource := voxpipe.TokenSourceFunc(func(context.Context) (string, error) {
        return os.Getenv("VOXPIPE_API_TOKEN"), nil
    })
    policy := voxpipe.DefaultRetryPolicy()
    policy.Timeout = 2 * time.Minute
    httpClient := voxpipe.NewHTTPClient(tokenSource, policy)

    client, err := ingestiongen.NewClientWithResponses(
        os.Getenv("VOXPIPE_API_URL"),
        ingestiongen.WithHTTPClient(httpClient),
    )
    if err != nil {
        return err
    }
    search, err := client.SearchTranscriptSegmentsWithResponse(ctx,
        &ingestiongen.SearchTranscriptSegmentsParams{Q: "delivery confirmation"})
    if err != nil {
        return err
    }
    if search.JSON200 == nil {
        return fmt.Errorf("search returned HTTP %d", search.StatusCode())
    }
    return nil
}
```

The generated client owns request/response models and URL encoding; the shared transport supplies bearer authentication, timeout and safe retry semantics. The complete local/test workflow and exact request bodies cover:

1. ingestion creation with a stable idempotency key, whole-file upload and finalization;
2. status polling and retrieval of an immutable transcript ID/revision;
3. structured extraction and result polling;
4. revision-bound evidence excerpt resolution;
5. transcript segment search pinned to the same transcript revision.

Follow [contracts/examples/consumer-api.md](../../../contracts/examples/consumer-api.md) for the complete runnable HTTP sequence, including required local scopes, environment variables, and payloads. Use the opt-in local speech Compose profile with its pre-provisioned model and a trusted loopback OpenAI-compatible extraction endpoint. No hosted ASR/LLM credentials or paid inference are required. Deterministic in-memory fake adapters are used by automated tests, not by a running API process; see [local speech workflow](../../../docs/operations/local-speech-workflow.md) and [structured intelligence](../../../docs/architecture/structured-intelligence.md).

Use `APIErrorFromResponse` to map a generated response's error body to a typed `*voxpipe.APIError`. Use `WalkCursorPages` for cursor-paginated endpoints; it rejects cursor loops and unbounded traversal.

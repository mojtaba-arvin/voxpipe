package voxpipe_test

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"sync/atomic"
	"testing"

	voxpipe "github.com/mojtaba-arvin/voxpipe/sdk/go"
	ingestiongen "github.com/mojtaba-arvin/voxpipe/sdk/go/generated/ingestion"
	webhookgen "github.com/mojtaba-arvin/voxpipe/sdk/go/generated/webhooks"
	"github.com/google/uuid"
)

func TestGeneratedClientsUseSharedTransportAndConformanceFixtures(t *testing.T) {
	var createFixture struct {
		IdempotencyKey string `json:"idempotency_key"`
		Body ingestiongen.CreateIngestionRequest `json:"body"`
	}
	createRequestBytes, err := os.ReadFile("../../sdk/conformance/fixtures/ingestion-create.request.json")
	if err != nil { t.Fatal(err) }
	if err := json.Unmarshal(createRequestBytes, &createFixture); err != nil { t.Fatal(err) }
	createResponse, err := os.ReadFile("../../sdk/conformance/fixtures/ingestion-create.response.json")
	if err != nil { t.Fatal(err) }
	transientError, err := os.ReadFile("../../sdk/conformance/fixtures/error-temporary-unavailable.json")
	if err != nil { t.Fatal(err) }

	searchRequestBytes, err := os.ReadFile("../../sdk/conformance/fixtures/transcript-search.request.json")
	if err != nil { t.Fatal(err) }
	var searchRequest struct {
		Query string `json:"q"`
		TranscriptID string `json:"transcript_id"`
		Revision int `json:"revision"`
		Limit int `json:"limit"`
		Offset int `json:"offset"`
	}
	if err := json.Unmarshal(searchRequestBytes, &searchRequest); err != nil { t.Fatal(err) }
	searchResponse, err := os.ReadFile("../../sdk/conformance/fixtures/transcript-search-empty.json")
	if err != nil { t.Fatal(err) }

	webhookRequestBytes, err := os.ReadFile("../../sdk/conformance/fixtures/webhook-poll.request.json")
	if err != nil { t.Fatal(err) }
	var webhookRequest struct {
		SubscriptionID string `json:"subscription_id"`
		Cursor string `json:"cursor"`
		Limit int `json:"limit"`
	}
	if err := json.Unmarshal(webhookRequestBytes, &webhookRequest); err != nil { t.Fatal(err) }
	webhookResponse, err := os.ReadFile("../../sdk/conformance/fixtures/webhook-poll-page.json")
	if err != nil { t.Fatal(err) }

	var createCalls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if got := r.Header.Get("Authorization"); got != "Bearer generated-token" {
			t.Errorf("authorization = %q", got)
		}
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/health/live":
			_, _ = w.Write([]byte(`{"status":"ok"}`))
		case "/v1/ingestions":
			if r.Method != http.MethodPost { t.Errorf("create method = %s", r.Method) }
			if got := r.Header.Get("Idempotency-Key"); got != createFixture.IdempotencyKey {
				t.Errorf("idempotency key = %q", got)
			}
			rawBody, err := io.ReadAll(r.Body)
			if err != nil { t.Errorf("read create body: %v", err) }
			var rawObject map[string]any
			if err := json.Unmarshal(rawBody, &rawObject); err != nil { t.Errorf("decode raw create body: %v", err) }
			if _, supplied := rawObject["tenant_id"]; supplied { t.Error("tenant identity must not be caller-supplied") }
			var body ingestiongen.CreateIngestionRequest
			if err := json.Unmarshal(rawBody, &body); err != nil {
				t.Errorf("decode create body: %v", err)
			}
			if body.ExpectedSizeBytes != createFixture.Body.ExpectedSizeBytes || body.ExpectedSha256 != createFixture.Body.ExpectedSha256 || body.Source.Kind != createFixture.Body.Source.Kind {
				t.Errorf("create body differs from shared fixture: %#v", body)
			}
			if createCalls.Add(1) == 1 {
				w.Header().Set("Retry-After", "0")
				w.WriteHeader(http.StatusServiceUnavailable)
				_, _ = w.Write(transientError)
				return
			}
			w.WriteHeader(http.StatusCreated)
			_, _ = w.Write(createResponse)
		case "/v1/webhook-subscriptions":
			_, _ = w.Write([]byte(`{"subscriptions":[]}`))
		case "/v1/webhook-subscriptions/" + webhookRequest.SubscriptionID + "/events":
			if got := r.URL.Query().Get("cursor"); got != webhookRequest.Cursor {
				t.Errorf("webhook cursor = %q", got)
			}
			if got := r.URL.Query().Get("limit"); got != "50" {
				t.Errorf("webhook limit = %q", got)
			}
			_, _ = w.Write(webhookResponse)
		case "/v1/transcripts/search":
			if got := r.URL.Query().Get("q"); got != searchRequest.Query {
				t.Errorf("search query = %q", got)
			}
			if got := r.URL.Query().Get("transcript_id"); got != searchRequest.TranscriptID {
				t.Errorf("search transcript ID = %q", got)
			}
			if got := r.URL.Query().Get("revision"); got != "1" {
				t.Errorf("search revision = %q", got)
			}
			if got := r.URL.Query().Get("limit"); got != "20" {
				t.Errorf("search limit = %q", got)
			}
			if got := r.URL.Query().Get("offset"); got != "0" {
				t.Errorf("search offset = %q", got)
			}
			_, _ = w.Write(searchResponse)
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()

	httpClient := voxpipe.NewHTTPClient(voxpipe.TokenSourceFunc(func(context.Context) (string, error) {
		return "generated-token", nil
	}), voxpipe.DefaultRetryPolicy())

	ingestionClient, err := ingestiongen.NewClientWithResponses(server.URL, ingestiongen.WithHTTPClient(httpClient))
	if err != nil { t.Fatal(err) }
	liveness, err := ingestionClient.GetLivenessWithResponse(context.Background())
	if err != nil { t.Fatal(err) }
	if liveness.StatusCode() != http.StatusOK || liveness.JSON200 == nil || string(liveness.JSON200.Status) != "ok" {
		t.Fatalf("unexpected liveness response: %#v", liveness)
	}

	createParams := &ingestiongen.CreateIngestionParams{IdempotencyKey: ingestiongen.IdempotencyKey(createFixture.IdempotencyKey)}
	created, err := ingestionClient.CreateIngestionWithResponse(context.Background(), createParams, createFixture.Body)
	if err != nil { t.Fatal(err) }
	if created.StatusCode() != http.StatusCreated || created.JSON201 == nil || string(created.JSON201.State) != "created" || createCalls.Load() != 2 {
		t.Fatalf("unexpected idempotent create response: %#v (calls=%d)", created, createCalls.Load())
	}

	webhookClient, err := webhookgen.NewClientWithResponses(server.URL, webhookgen.WithHTTPClient(httpClient))
	if err != nil { t.Fatal(err) }
	subscriptions, err := webhookClient.ListWebhookSubscriptionsWithResponse(context.Background())
	if err != nil { t.Fatal(err) }
	if subscriptions.StatusCode() != http.StatusOK || subscriptions.JSON200 == nil || len(subscriptions.JSON200.Subscriptions) != 0 {
		t.Fatalf("unexpected webhook response: %#v", subscriptions)
	}
	subscriptionID, err := uuid.Parse(webhookRequest.SubscriptionID)
	if err != nil { t.Fatal(err) }
	webhookLimit := webhookRequest.Limit
	cursor := webhookRequest.Cursor
	poll, err := webhookClient.PollWebhookSubscriptionEventsWithResponse(context.Background(),
		webhookgen.SubscriptionID(subscriptionID),
		&webhookgen.PollWebhookSubscriptionEventsParams{Cursor: &cursor, Limit: &webhookLimit})
	if err != nil { t.Fatal(err) }
	if poll.StatusCode() != http.StatusOK || poll.JSON200 == nil || poll.JSON200.NextCursor != "opaque-cursor-002" || !poll.JSON200.HasMore {
		t.Fatalf("unexpected webhook polling response: %#v", poll)
	}

	searchLimit, searchOffset, revision := searchRequest.Limit, searchRequest.Offset, searchRequest.Revision
	transcriptID, err := uuid.Parse(searchRequest.TranscriptID)
	if err != nil { t.Fatal(err) }
	searchResult, err := ingestionClient.SearchTranscriptSegmentsWithResponse(context.Background(), &ingestiongen.SearchTranscriptSegmentsParams{
		Q: searchRequest.Query, TranscriptId: &transcriptID, Revision: &revision, Limit: &searchLimit, Offset: &searchOffset,
	})
	if err != nil { t.Fatal(err) }
	if searchResult.StatusCode() != http.StatusOK || searchResult.JSON200 == nil || searchResult.JSON200.Limit != searchRequest.Limit || searchResult.JSON200.Offset != searchRequest.Offset {
		t.Fatalf("unexpected transcript search response: %#v", searchResult)
	}
}

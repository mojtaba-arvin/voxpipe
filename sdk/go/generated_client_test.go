package voxpipe_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/mojtaba-arvin/voxpipe/sdk/go"
	ingestiongen "github.com/mojtaba-arvin/voxpipe/sdk/go/generated/ingestion"
	webhookgen "github.com/mojtaba-arvin/voxpipe/sdk/go/generated/webhooks"
)

func TestGeneratedClientsUseSharedAuthenticatedTransport(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if got := r.Header.Get("Authorization"); got != "Bearer generated-token" {
			t.Errorf("authorization = %q", got)
		}
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/health/live":
			_, _ = w.Write([]byte(`{"status":"ok"}`))
		case "/v1/webhook-subscriptions":
			_, _ = w.Write([]byte(`{"subscriptions":[]}`))
		case "/v1/transcripts/search":
			if got := r.URL.Query().Get("q"); got != "example query" {
				t.Errorf("search query = %q", got)
			}
			if got := r.URL.Query().Get("limit"); got != "20" {
				t.Errorf("search limit = %q", got)
			}
			_, _ = w.Write([]byte(`{"items":[],"limit":20,"offset":0}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()

	httpClient := voxpipe.NewHTTPClient(voxpipe.TokenSourceFunc(func(context.Context) (string, error) {
		return "generated-token", nil
	}), voxpipe.DefaultRetryPolicy())

	ingestionClient, err := ingestiongen.NewClientWithResponses(server.URL, ingestiongen.WithHTTPClient(httpClient))
	if err != nil {
		t.Fatal(err)
	}
	liveness, err := ingestionClient.GetLivenessWithResponse(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if liveness.StatusCode() != http.StatusOK || liveness.JSON200 == nil || string(liveness.JSON200.Status) != "ok" {
		t.Fatalf("unexpected liveness response: %#v", liveness)
	}

	webhookClient, err := webhookgen.NewClientWithResponses(server.URL, webhookgen.WithHTTPClient(httpClient))
	if err != nil {
		t.Fatal(err)
	}
	subscriptions, err := webhookClient.ListWebhookSubscriptionsWithResponse(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	if subscriptions.StatusCode() != http.StatusOK || subscriptions.JSON200 == nil || len(subscriptions.JSON200.Subscriptions) != 0 {
		t.Fatalf("unexpected webhook response: %#v", subscriptions)
	}

	limit := 20
	search, err := ingestionClient.SearchTranscriptSegmentsWithResponse(context.Background(), &ingestiongen.SearchTranscriptSegmentsParams{
		Q: "example query", Limit: &limit,
	})
	if err != nil {
		t.Fatal(err)
	}
	if search.StatusCode() != http.StatusOK || search.JSON200 == nil || search.JSON200.Limit != 20 {
		t.Fatalf("unexpected transcript search response: %#v", search)
	}
}

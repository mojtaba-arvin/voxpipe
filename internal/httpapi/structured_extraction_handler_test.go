package httpapi

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"testing"
	"time"
)

type structuredMemoryStore struct {
	*memoryStore
	created   map[string]any
	fetched   map[string]any
	createErr error
	fetchErr  error
}

func (m *structuredMemoryStore) CreateStructuredExtraction(
	_ context.Context, tenant, transcript string, revision int,
) (map[string]any, error) {
	if m.createErr != nil {
		return nil, m.createErr
	}
	if tenant == "" || transcript == "" || revision < 1 {
		return nil, ErrConflict
	}
	return cloneMap(m.created), nil
}

func (m *structuredMemoryStore) GetStructuredExtraction(
	_ context.Context, tenant, extraction string,
) (map[string]any, error) {
	if m.fetchErr != nil {
		return nil, m.fetchErr
	}
	if tenant == "" || extraction == "" {
		return nil, ErrNotFound
	}
	return cloneMap(m.fetched), nil
}

func structuredTestServer(t *testing.T, scopes string) (*Server, string, string) {
	t.Helper()
	tenant := "11111111-1111-4111-8111-111111111111"
	token := "voxpipe-structured-test-token"
	digest := sha256.Sum256([]byte(token))
	auth, err := NewStaticTokenAuthenticator([]string{
		hex.EncodeToString(digest[:]) + ":" + tenant + ":" + scopes,
	})
	if err != nil {
		t.Fatal(err)
	}
	stager, err := NewLocalStager(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	store := &structuredMemoryStore{
		memoryStore: newMemoryStore(),
		created: map[string]any{
			"extraction_id": "22222222-2222-4222-8222-222222222222",
			"asset_id": "44444444-4444-4444-8444-444444444444",
			"transcript_id": "33333333-3333-4333-8333-333333333333",
			"revision": float64(2),
			"state": "pending",
		},
		fetched: map[string]any{
			"extraction_id": "22222222-2222-4222-8222-222222222222",
			"asset_id": "44444444-4444-4444-8444-444444444444",
			"state": "completed",
			"result": map[string]any{
				"entities": []any{}, "events": []any{}, "topics": []any{},
				"relations": []any{}, "action_items": []any{},
			},
		},
	}
	server, err := NewServer(store, auth, stager, 1024, time.Hour, 3)
	if err != nil {
		t.Fatal(err)
	}
	return server, token, tenant
}


func TestStructuredExtractionUUIDMatchesPythonUUID5Contract(t *testing.T) {
	tenant := "11111111-1111-4111-8111-111111111111"
	transcript := "33333333-3333-4333-8333-333333333333"
	key := "structured-extraction:" + transcript + ":1"
	if got, want := uuid5URL(tenant+":"+key), "d37ba0dd-97ab-5c2a-b89e-a20c81132f0e"; got != want {
		t.Fatalf("UUIDv5 mismatch: got %s want %s", got, want)
	}
}

func TestStructuredExtractionCreateAndGetRequireDedicatedScopes(t *testing.T) {
	t.Setenv("VOXPIPE_STRUCTURED_LLM_ENDPOINT", "http://127.0.0.1:11434/v1")
	t.Setenv("VOXPIPE_STRUCTURED_LLM_MODEL", "qwen2.5:3b")
	t.Setenv("VOXPIPE_STRUCTURED_LLM_MODEL_VERSION", "sha256:test")
	server, token, _ := structuredTestServer(t, "transcript:extract,structured:read")
	handler := server.Handler()
	transcriptID := "33333333-3333-4333-8333-333333333333"
	created := request(
		handler, http.MethodPost, "/v1/transcripts/"+transcriptID+"/extractions",
		token, []byte(`{"revision":2}`),
	)
	if created.Code != http.StatusAccepted {
		t.Fatalf("create status=%d body=%s", created.Code, created.Body.String())
	}
	createdBody := decodeResponse(t, created)
	extractionID, _ := createdBody["extraction_id"].(string)
	if extractionID != "22222222-2222-4222-8222-222222222222" || createdBody["state"] != "pending" {
		t.Fatalf("unexpected create response: %#v", createdBody)
	}
	fetched := request(handler, http.MethodGet, "/v1/extractions/"+extractionID, token, nil)
	if fetched.Code != http.StatusOK {
		t.Fatalf("get status=%d body=%s", fetched.Code, fetched.Body.String())
	}
	fetchedBody := decodeResponse(t, fetched)
	if fetchedBody["state"] != "completed" || fetchedBody["result"] == nil {
		t.Fatalf("unexpected extraction response: %#v", fetchedBody)
	}
	store := server.store.(*structuredMemoryStore)
	if len(store.auditEvents) != 2 {
		t.Fatalf("expected request and read audit events, got %#v", store.auditEvents)
	}
	if store.auditEvents[0]["event_type"] != "structured_extraction.request" ||
		store.auditEvents[1]["event_type"] != "structured_extraction.read" {
		t.Fatalf("unexpected extraction audit events: %#v", store.auditEvents)
	}
}

func TestStructuredExtractionRejectsInvalidRequestAndMissingScopes(t *testing.T) {
	server, token, _ := structuredTestServer(t, "transcript:extract")
	handler := server.Handler()
	transcriptID := "33333333-3333-4333-8333-333333333333"
	for _, body := range [][]byte{
		[]byte(`{}`),
		[]byte(`{"revision":0}`),
		[]byte(`{"revision":1,"tenant_id":"bad"}`),
		[]byte(`{"revision":1} {}`),
	} {
		response := request(handler, http.MethodPost, "/v1/transcripts/"+transcriptID+"/extractions", token, body)
		if response.Code != http.StatusBadRequest {
			t.Fatalf("body=%s status=%d", body, response.Code)
		}
	}
	denied := request(
		handler, http.MethodGet,
		"/v1/extractions/22222222-2222-4222-8222-222222222222", token, nil,
	)
	if denied.Code != http.StatusForbidden {
		t.Fatalf("missing structured:read scope status=%d", denied.Code)
	}
}


func TestStructuredExtractionRequiresExplicitProviderConfiguration(t *testing.T) {
	t.Setenv("VOXPIPE_STRUCTURED_LLM_ENDPOINT", "")
	t.Setenv("VOXPIPE_STRUCTURED_LLM_MODEL", "")
	t.Setenv("VOXPIPE_STRUCTURED_LLM_MODEL_VERSION", "")
	server, token, _ := structuredTestServer(t, "transcript:extract")
	transcriptID := "33333333-3333-4333-8333-333333333333"
	response := request(
		server.Handler(), http.MethodPost, "/v1/transcripts/"+transcriptID+"/extractions",
		token, []byte(`{"revision":1}`),
	)
	if response.Code != http.StatusServiceUnavailable {
		t.Fatalf("unconfigured provider status=%d body=%s", response.Code, response.Body.String())
	}
	if body := decodeResponse(t, response); body["code"] != "STRUCTURED_EXTRACTION_NOT_CONFIGURED" {
		t.Fatalf("unexpected error response: %#v", body)
	}
}

func TestStructuredExtractionRequiresExtractScope(t *testing.T) {
	server, token, _ := structuredTestServer(t, "structured:read")
	transcriptID := "33333333-3333-4333-8333-333333333333"
	response := request(
		server.Handler(), http.MethodPost, "/v1/transcripts/"+transcriptID+"/extractions",
		token, []byte(`{"revision":1}`),
	)
	if response.Code != http.StatusForbidden {
		t.Fatalf("missing transcript:extract scope status=%d", response.Code)
	}
}

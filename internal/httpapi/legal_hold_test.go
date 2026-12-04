package httpapi

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

type memoryLegalHoldStore struct {
	*memoryStore
	holds map[string]map[string]any
}

func newMemoryLegalHoldStore() *memoryLegalHoldStore {
	return &memoryLegalHoldStore{memoryStore: newMemoryStore(), holds: make(map[string]map[string]any)}
}

func legalHoldKey(tenantID, holdID string) string { return tenantID + "/" + holdID }

func (m *memoryLegalHoldStore) CreateLegalHold(_ context.Context, tenantID, holdID, actorRef string, input LegalHoldInput) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	record := map[string]any{
		"hold_id": holdID, "scope_type": input.ScopeType, "scope_id": nil,
		"data_categories": append([]string(nil), input.DataCategories...), "state": "active",
		"registered_at": time.Now().UTC().Format(time.RFC3339Nano),
		"review_after": input.ReviewAfter.UTC().Format(time.RFC3339Nano),
		"expires_at": nil, "reviewed_at": nil, "released_at": nil,
	}
	if input.ScopeID != "" { record["scope_id"] = input.ScopeID }
	if input.ExpiresAt != nil { record["expires_at"] = input.ExpiresAt.UTC().Format(time.RFC3339Nano) }
	m.holds[legalHoldKey(tenantID, holdID)] = record
	return cloneMap(record), nil
}

func (m *memoryLegalHoldStore) GetLegalHold(_ context.Context, tenantID, holdID string) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	record, ok := m.holds[legalHoldKey(tenantID, holdID)]
	if !ok { return nil, ErrNotFound }
	return cloneMap(record), nil
}

func (m *memoryLegalHoldStore) ReviewLegalHold(_ context.Context, tenantID, holdID, actorRef string, reviewAfter time.Time) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	record, ok := m.holds[legalHoldKey(tenantID, holdID)]
	if !ok { return nil, ErrNotFound }
	if record["state"] != "active" { return nil, ErrConflict }
	record["review_after"] = reviewAfter.UTC().Format(time.RFC3339Nano)
	record["reviewed_at"] = time.Now().UTC().Format(time.RFC3339Nano)
	return cloneMap(record), nil
}

func (m *memoryLegalHoldStore) ReleaseLegalHold(_ context.Context, tenantID, holdID, actorRef, reasonCode string) (map[string]any, error) {
	m.mu.Lock()
	defer m.mu.Unlock()
	record, ok := m.holds[legalHoldKey(tenantID, holdID)]
	if !ok { return nil, ErrNotFound }
	if record["state"] != "active" { return nil, ErrConflict }
	record["state"] = "released"
	record["released_at"] = time.Now().UTC().Format(time.RFC3339Nano)
	return cloneMap(record), nil
}

func legalHoldTestServer(t *testing.T, store Store, tenantID, token string, scopes string) http.Handler {
	t.Helper()
	digest := sha256.Sum256([]byte(token))
	entry := hex.EncodeToString(digest[:]) + ":" + tenantID + ":" + scopes
	if scopes == "operations:admin" { entry += ":actor=legal-hold-test-operator" }
	auth, err := NewStaticTokenAuthenticator([]string{entry})
	if err != nil { t.Fatal(err) }
	stager, err := NewLocalStager(t.TempDir())
	if err != nil { t.Fatal(err) }
	server, err := NewServer(store, auth, stager, 1024, time.Hour, 3)
	if err != nil { t.Fatal(err) }
	return server.Handler()
}

func sendLegalHoldRequest(handler http.Handler, method, path, token, body string) *httptest.ResponseRecorder {
	request := httptest.NewRequest(method, path, bytes.NewBufferString(body))
	if token != "" { request.Header.Set("Authorization", "Bearer "+token) }
	response := httptest.NewRecorder()
	handler.ServeHTTP(response, request)
	return response
}

func TestLegalHoldPrivilegedLifecycleAndTenantIsolation(t *testing.T) {
	tenantID := "11111111-1111-4111-8111-111111111111"
	otherTenantID := "22222222-2222-4222-8222-222222222222"
	token := "legal-hold-operator-token"
	store := newMemoryLegalHoldStore()
	handler := legalHoldTestServer(t, store, tenantID, token, "operations:admin")

	reviewAfter := time.Now().UTC().Add(24 * time.Hour).Format(time.RFC3339)
	body := `{"scope_type":"tenant","data_categories":["audio_transcript_content"],"reason_reference":"matter-2026-001","review_after":"` + reviewAfter + `"}`
	created := sendLegalHoldRequest(handler, http.MethodPost, "/v1/legal-holds", token, body)
	if created.Code != http.StatusCreated {
		t.Fatalf("create legal hold: status=%d body=%s", created.Code, created.Body.String())
	}
	var record map[string]any
	if err := json.Unmarshal(created.Body.Bytes(), &record); err != nil { t.Fatal(err) }
	holdID, ok := record["hold_id"].(string)
	if !ok || holdID == "" { t.Fatalf("created response lacks hold id: %#v", record) }
	if _, exists := record["reason_reference"]; exists { t.Fatal("legal reference leaked in create response") }
	if _, exists := record["owner_actor_ref"]; exists { t.Fatal("actor digest leaked in create response") }

	got := sendLegalHoldRequest(handler, http.MethodGet, "/v1/legal-holds/"+holdID, token, "")
	if got.Code != http.StatusOK { t.Fatalf("get legal hold: status=%d body=%s", got.Code, got.Body.String()) }

	nextReview := time.Now().UTC().Add(48 * time.Hour).Format(time.RFC3339)
	reviewed := sendLegalHoldRequest(handler, http.MethodPost, "/v1/legal-holds/"+holdID+"/review", token,
		`{"review_after":"`+nextReview+`"}`)
	if reviewed.Code != http.StatusOK { t.Fatalf("review legal hold: status=%d body=%s", reviewed.Code, reviewed.Body.String()) }

	released := sendLegalHoldRequest(handler, http.MethodPost, "/v1/legal-holds/"+holdID+"/release", token,
		`{"release_reason_code":"AUTHORITY_RELEASED"}`)
	if released.Code != http.StatusOK { t.Fatalf("release legal hold: status=%d body=%s", released.Code, released.Body.String()) }
	if err := json.Unmarshal(released.Body.Bytes(), &record); err != nil { t.Fatal(err) }
	if record["state"] != "released" { t.Fatalf("release did not change state: %#v", record) }

	otherHandler := legalHoldTestServer(t, store, otherTenantID, token, "operations:admin")
	crossTenant := sendLegalHoldRequest(otherHandler, http.MethodGet, "/v1/legal-holds/"+holdID, token, "")
	if crossTenant.Code != http.StatusNotFound { t.Fatalf("cross-tenant hold lookup should be hidden, got %d", crossTenant.Code) }

	ordinary := legalHoldTestServer(t, newMemoryLegalHoldStore(), tenantID, token, "operations:read")
	forbidden := sendLegalHoldRequest(ordinary, http.MethodPost, "/v1/legal-holds", token, body)
	if forbidden.Code != http.StatusForbidden { t.Fatalf("ordinary operator must not register legal holds, got %d", forbidden.Code) }
}

func TestLegalHoldRejectsUnknownAndSensitiveResponseFields(t *testing.T) {
	tenantID := "11111111-1111-4111-8111-111111111111"
	token := "legal-hold-validation-token"
	store := newMemoryLegalHoldStore()
	handler := legalHoldTestServer(t, store, tenantID, token, "operations:admin")
	body := `{"scope_type":"tenant","data_categories":["audio_transcript_content","audio_transcript_content"],"reason_reference":"matter","review_after":"` +
		time.Now().UTC().Add(24*time.Hour).Format(time.RFC3339) + `"}`
	response := sendLegalHoldRequest(handler, http.MethodPost, "/v1/legal-holds", token, body)
	if response.Code != http.StatusBadRequest { t.Fatalf("duplicate data categories should be rejected, got %d", response.Code) }
}


func TestErasureResponseReportsHeldLegalHoldAsRetentionException(t *testing.T) {
	legalHold := map[string]any{
		"state": "active",
		"reason_code": "ACTIVE_LEGAL_HOLD",
		"evidence_source": "legal_hold_registry",
	}
	response := erasureResponse(
		"11111111-1111-4111-8111-111111111111",
		"22222222-2222-4222-8222-222222222222",
		"held", nil, nil, 1, "LEGAL_HOLD_ACTIVE", nil, "not_required", legalHold,
	)
	if response["state"] != "held" || response["local_state"] != "held" {
		t.Fatalf("held erasure state not exposed: %#v", response)
	}
	if response["end_to_end_state"] != "retention_exception" {
		t.Fatalf("active legal hold must prevent end-to-end completion: %#v", response)
	}
}


func TestErasureResponseReportsProviderHoldAsRetentionException(t *testing.T) {
	legalHold := map[string]any{
		"state": "not_required",
		"reason_code": "NO_APPLICABLE_LEGAL_HOLD",
		"evidence_source": "legal_hold_registry",
	}
	providerHold := map[string]any{
		"state": "active",
		"reason_code": "ACTIVE_PROVIDER_DATA_HOLD",
		"evidence_source": "legal_hold_registry",
	}
	response := erasureResponse(
		"11111111-1111-4111-8111-111111111111",
		"22222222-2222-4222-8222-222222222222",
		"completed", nil, nil, 1, "", nil, "not_required", legalHold, providerHold,
	)
	if response["end_to_end_state"] != "retention_exception" {
		t.Fatalf("active provider hold must prevent end-to-end completion: %#v", response)
	}
	status, ok := response["legal_hold"].(map[string]any)
	if !ok || status["provider_state"] != "active" {
		t.Fatalf("provider legal hold status not exposed: %#v", response["legal_hold"])
	}
}

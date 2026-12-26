package httpapi

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"sort"
	"strings"
	"sync"
	"testing"
	"time"
)

type webhookMemoryStore struct {
	*memoryStore
	webhookMu sync.Mutex
	subscriptions map[string]WebhookSubscription
	deleted map[string]bool
	events map[string][]WebhookEvent
	deliveries map[string]WebhookDelivery
	deliveryAttempts map[string][]WebhookDeliveryAttempt
}

func newWebhookMemoryStore(base *memoryStore) *webhookMemoryStore {
	return &webhookMemoryStore{
		memoryStore: base,
		subscriptions: make(map[string]WebhookSubscription),
		deleted: make(map[string]bool),
		events: make(map[string][]WebhookEvent),
		deliveries: make(map[string]WebhookDelivery),
		deliveryAttempts: make(map[string][]WebhookDeliveryAttempt),
	}
}

func webhookMemoryKey(tenantID, id string) string { return tenantID + "/" + id }

func (s *webhookMemoryStore) CreateWebhookSubscription(_ context.Context, tenantID string, value WebhookSubscription) error {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	count := 0
	for key := range s.subscriptions { if strings.HasPrefix(key, tenantID+"/") && !s.deleted[key] { count++ } }
	if count >= maxWebhookSubscriptionsPerTenant {
		return ErrConflict
	}
	key := webhookMemoryKey(tenantID, value.ID)
	if _, exists := s.subscriptions[key]; exists {
		return ErrConflict
	}
	now := time.Now().UTC()
	value.CreatedAt, value.UpdatedAt = now, now
	s.subscriptions[key] = value
	return nil
}

func (s *webhookMemoryStore) GetWebhookSubscription(_ context.Context, tenantID, id string) (WebhookSubscription, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	key := webhookMemoryKey(tenantID, id)
	value, ok := s.subscriptions[key]
	if !ok || s.deleted[key] { return WebhookSubscription{}, ErrNotFound }
	value.EventTypes = append([]string(nil), value.EventTypes...)
	value.SecretCiphertext = append([]byte(nil), value.SecretCiphertext...)
	value.SecretNonce = append([]byte(nil), value.SecretNonce...)
	value.PreviousSecretCiphertext = append([]byte(nil), value.PreviousSecretCiphertext...)
	value.PreviousSecretNonce = append([]byte(nil), value.PreviousSecretNonce...)
	return value, nil
}

func (s *webhookMemoryStore) ListWebhookSubscriptions(_ context.Context, tenantID string) ([]WebhookSubscription, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	values := make([]WebhookSubscription, 0)
	for key, value := range s.subscriptions {
		if !strings.HasPrefix(key, tenantID+"/") || s.deleted[key] {
			continue
		}
		value.EventTypes = append([]string(nil), value.EventTypes...)
		value.SecretCiphertext, value.SecretNonce = nil, nil
		value.PreviousSecretCiphertext, value.PreviousSecretNonce = nil, nil
		values = append(values, value)
	}
	sort.Slice(values, func(i, j int) bool { return values[i].CreatedAt.Before(values[j].CreatedAt) })
	return values, nil
}

func (s *webhookMemoryStore) UpdateWebhookSubscription(_ context.Context, tenantID string, value WebhookSubscription) error {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	key := webhookMemoryKey(tenantID, value.ID)
	current, ok := s.subscriptions[key]
	if !ok || s.deleted[key] {
		return ErrNotFound
	}
	current.EndpointURL, current.EventTypes, current.Enabled = value.EndpointURL, append([]string(nil), value.EventTypes...), value.Enabled
	current.UpdatedAt = time.Now().UTC()
	s.subscriptions[key] = current
	return nil
}

func (s *webhookMemoryStore) RotateWebhookSubscriptionSecret(_ context.Context, tenantID, id, keyID string, ciphertext, nonce []byte, validUntil time.Time) (WebhookSubscription, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	key := webhookMemoryKey(tenantID, id)
	current, ok := s.subscriptions[key]
	if !ok || s.deleted[key] { return WebhookSubscription{}, ErrNotFound }
	current.PreviousKeyID = current.KeyID
	current.PreviousSecretCiphertext = append([]byte(nil), current.SecretCiphertext...)
	current.PreviousSecretNonce = append([]byte(nil), current.SecretNonce...)
	current.PreviousValidUntil = &validUntil
	current.KeyID = keyID
	current.SecretCiphertext = append([]byte(nil), ciphertext...)
	current.SecretNonce = append([]byte(nil), nonce...)
	current.UpdatedAt = time.Now().UTC()
	s.subscriptions[key] = current
	return current, nil
}

func (s *webhookMemoryStore) DeleteWebhookSubscription(_ context.Context, tenantID, id string) error {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	key := webhookMemoryKey(tenantID, id)
	if _, ok := s.subscriptions[key]; !ok || s.deleted[key] {
		return ErrNotFound
	}
	s.deleted[key] = true
	return nil
}

func (s *webhookMemoryStore) ListTenantEvents(_ context.Context, tenantID string, eventTypes []string, since time.Time, afterEventID string, limit int) ([]WebhookEvent, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	allowed := make(map[string]struct{}, len(eventTypes))
	for _, eventType := range eventTypes { allowed[eventType] = struct{}{} }
	values := make([]WebhookEvent, 0)
	for _, event := range s.events[tenantID] {
		if _, ok := allowed[event.EventType]; !ok {
			continue
		}
		if event.OccurredAt.Before(since) || (event.OccurredAt.Equal(since) && afterEventID != "" && event.ID <= afterEventID) {
			continue
		}
		event.Metadata = sanitizeAuditMetadata(event.Metadata)
		values = append(values, event)
	}
	sort.Slice(values, func(i, j int) bool {
		if values[i].OccurredAt.Equal(values[j].OccurredAt) {
			return values[i].ID < values[j].ID
		}
		return values[i].OccurredAt.Before(values[j].OccurredAt)
	})
	if len(values) > limit {
		values = values[:limit]
	}
	return values, nil
}

func webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID string) string {
	return tenantID + "/" + subscriptionID + "/" + deliveryID
}

func (s *webhookMemoryStore) ListWebhookDeliveries(_ context.Context, tenantID, subscriptionID, state string, cursor *WebhookDeliveryCursor, limit int) ([]WebhookDelivery, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	subscriptionKey := webhookMemoryKey(tenantID, subscriptionID)
	if _, ok := s.subscriptions[subscriptionKey]; !ok || s.deleted[subscriptionKey] {
		return nil, ErrNotFound
	}
	values := make([]WebhookDelivery, 0)
	prefix := tenantID + "/" + subscriptionID + "/"
	for key, value := range s.deliveries {
		if !strings.HasPrefix(key, prefix) || (state != "" && value.State != state) {
			continue
		}
		if cursor != nil && !(value.CreatedAt.Before(cursor.CreatedAt) ||
			(value.CreatedAt.Equal(cursor.CreatedAt) && value.DeliveryID < cursor.DeliveryID)) {
			continue
		}
		values = append(values, value)
	}
	sort.Slice(values, func(i, j int) bool {
		if values[i].CreatedAt.Equal(values[j].CreatedAt) {
			return values[i].DeliveryID > values[j].DeliveryID
		}
		return values[i].CreatedAt.After(values[j].CreatedAt)
	})
	if len(values) > limit {
		values = values[:limit]
	}
	return values, nil
}

func (s *webhookMemoryStore) GetWebhookDelivery(_ context.Context, tenantID, subscriptionID, deliveryID string) (WebhookDeliveryDetail, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	subscriptionKey := webhookMemoryKey(tenantID, subscriptionID)
	if _, ok := s.subscriptions[subscriptionKey]; !ok || s.deleted[subscriptionKey] {
		return WebhookDeliveryDetail{}, ErrNotFound
	}
	key := webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID)
	value, ok := s.deliveries[key]
	if !ok {
		return WebhookDeliveryDetail{}, ErrNotFound
	}
	attempts := append([]WebhookDeliveryAttempt(nil), s.deliveryAttempts[key]...)
	return WebhookDeliveryDetail{Delivery: value, Attempts: attempts}, nil
}

func (s *webhookMemoryStore) ReplayWebhookDelivery(_ context.Context, tenantID, subscriptionID, deliveryID string) (WebhookDelivery, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	subscriptionKey := webhookMemoryKey(tenantID, subscriptionID)
	subscription, ok := s.subscriptions[subscriptionKey]
	if !ok || s.deleted[subscriptionKey] {
		return WebhookDelivery{}, ErrNotFound
	}
	key := webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID)
	value, ok := s.deliveries[key]
	if !ok {
		return WebhookDelivery{}, ErrNotFound
	}
	if value.State != "dead_letter" || !subscription.Enabled {
		return WebhookDelivery{}, ErrConflict
	}
	value.State = "pending"
	value.CycleNumber++
	value.AttemptCount = 0
	value.ReplayCount++
	value.NextAttemptAt = time.Now().UTC()
	value.DeadLetteredAt = nil
	value.UpdatedAt = time.Now().UTC()
	s.deliveries[key] = value
	s.events[tenantID] = append(s.events[tenantID], WebhookEvent{
		ID: deliveryID, EventType: "webhook.delivery.replayed", OccurredAt: value.UpdatedAt,
		Metadata: map[string]any{"subscription_id": subscriptionID},
	})
	return value, nil
}

func webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID string) string {
	return tenantID + "/" + subscriptionID + "/" + deliveryID
}

func (s *webhookMemoryStore) ListWebhookDeliveries(_ context.Context, tenantID, subscriptionID, state string, cursor *WebhookDeliveryCursor, limit int) ([]WebhookDelivery, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	subscriptionKey := webhookMemoryKey(tenantID, subscriptionID)
	if _, ok := s.subscriptions[subscriptionKey]; !ok || s.deleted[subscriptionKey] {
		return nil, ErrNotFound
	}
	values := make([]WebhookDelivery, 0)
	prefix := tenantID + "/" + subscriptionID + "/"
	for key, value := range s.deliveries {
		if !strings.HasPrefix(key, prefix) || (state != "" && value.State != state) { continue }
		if cursor != nil && !(value.CreatedAt.Before(cursor.CreatedAt) ||
			(value.CreatedAt.Equal(cursor.CreatedAt) && value.DeliveryID < cursor.DeliveryID)) { continue }
		values = append(values, value)
	}
	sort.Slice(values, func(i, j int) bool {
		if values[i].CreatedAt.Equal(values[j].CreatedAt) { return values[i].DeliveryID > values[j].DeliveryID }
		return values[i].CreatedAt.After(values[j].CreatedAt)
	})
	if len(values) > limit { values = values[:limit] }
	return values, nil
}

func (s *webhookMemoryStore) GetWebhookDelivery(_ context.Context, tenantID, subscriptionID, deliveryID string) (WebhookDeliveryDetail, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	subscriptionKey := webhookMemoryKey(tenantID, subscriptionID)
	if _, ok := s.subscriptions[subscriptionKey]; !ok || s.deleted[subscriptionKey] { return WebhookDeliveryDetail{}, ErrNotFound }
	key := webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID)
	value, ok := s.deliveries[key]
	if !ok { return WebhookDeliveryDetail{}, ErrNotFound }
	attempts := append([]WebhookDeliveryAttempt(nil), s.deliveryAttempts[key]...)
	return WebhookDeliveryDetail{Delivery: value, Attempts: attempts}, nil
}

func (s *webhookMemoryStore) ReplayWebhookDelivery(_ context.Context, tenantID, subscriptionID, deliveryID string) (WebhookDelivery, error) {
	s.webhookMu.Lock()
	defer s.webhookMu.Unlock()
	subscriptionKey := webhookMemoryKey(tenantID, subscriptionID)
	subscription, ok := s.subscriptions[subscriptionKey]
	if !ok || s.deleted[subscriptionKey] { return WebhookDelivery{}, ErrNotFound }
	key := webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID)
	value, ok := s.deliveries[key]
	if !ok { return WebhookDelivery{}, ErrNotFound }
	if value.State != "dead_letter" || !subscription.Enabled { return WebhookDelivery{}, ErrConflict }
	value.State = "pending"
	value.CycleNumber++
	value.AttemptCount = 0
	value.ReplayCount++
	value.NextAttemptAt = time.Now().UTC()
	value.DeadLetteredAt = nil
	value.UpdatedAt = time.Now().UTC()
	s.deliveries[key] = value
	s.events[tenantID] = append(s.events[tenantID], WebhookEvent{
		ID: deliveryID, EventType: "webhook.delivery.replayed", OccurredAt: value.UpdatedAt,
		Metadata: map[string]any{"subscription_id": subscriptionID},
	})
	return value, nil
}

type fakeWebhookSender struct {
	status int
	err error
	calls int
	lastDestination string
	lastKeyID string
	lastSecret string
	lastEvent map[string]any
}

func (s *fakeWebhookSender) Send(_ context.Context, destination, keyID, secret string, event map[string]any) (int, error) {
	s.calls++
	s.lastDestination, s.lastKeyID, s.lastSecret = destination, keyID, secret
	s.lastEvent = event
	return s.status, s.err
}

func webhookTokenEntry(token, tenantID, scopes string) string {
	digest := sha256.Sum256([]byte(token))
	return hex.EncodeToString(digest[:]) + ":" + tenantID + ":" + scopes
}

func newWebhookTestServer(t *testing.T) (*Server, *webhookMemoryStore, string, string, string, *fakeWebhookSender) {
	t.Helper()
	server, baseStore, tenantID, token := testServer(t)
	store := newWebhookMemoryStore(baseStore)
	server.store = store
	otherTenant := "22222222-2222-4222-8222-222222222222"
	otherToken := "voxpipe-webhook-other-tenant"
	readOnlyToken := "voxpipe-webhook-read-only"
	auth, err := NewStaticTokenAuthenticator([]string{
		webhookTokenEntry(token, tenantID, "webhook:read,webhook:write"),
		webhookTokenEntry(otherToken, otherTenant, "webhook:read,webhook:write"),
		webhookTokenEntry(readOnlyToken, tenantID, "webhook:read"),
	})
	if err != nil {
		t.Fatal(err)
	}
	server.auth = auth
	fixedNow := time.Date(2026, 12, 26, 10, 0, 0, 0, time.UTC)
	server.clock = func() time.Time { return fixedNow }
	server.webhookResolver = staticWebhookResolver{addresses: []net.IPAddr{{IP: net.ParseIP("8.8.8.8")}}}
	sender := &fakeWebhookSender{status: http.StatusNoContent}
	server.webhookSender = sender
	vault, err := NewWebhookSecretVault(bytes.Repeat([]byte{0x42}, 32))
	if err != nil {
		t.Fatal(err)
	}
	if err := server.SetWebhookSecretVault(vault); err != nil {
		t.Fatal(err)
	}
	return server, store, tenantID, token, otherToken, sender
}

func createTestWebhookSubscription(t *testing.T, handler http.Handler, token string, eventTypes []string) map[string]any {
	t.Helper()
	body, _ := json.Marshal(createWebhookSubscriptionRequest{EndpointURL: "https://hooks.example.com/events", EventTypes: eventTypes})
	response := request(handler, http.MethodPost, "/v1/webhook-subscriptions", token, body)
	if response.Code != http.StatusCreated {
		t.Fatalf("create webhook subscription: %d %s", response.Code, response.Body.String())
	}
	return decodeResponse(t, response)
}

func TestWebhookSubscriptionLifecycleAndSecretRedaction(t *testing.T) {
	server, _, _, token, otherToken, _ := newWebhookTestServer(t)
	handler := server.Handler()
	created := createTestWebhookSubscription(t, handler, token, []string{"ingestion.created", "asset.erasure_requested"})
	secret, ok := created["secret"].(string)
	if !ok || len(secret) < 32 {
		t.Fatal("create response must return the new secret once")
	}
	subscription := created["subscription"].(map[string]any)
	id := subscription["subscription_id"].(string)
	if subscription["enabled"] != true {
		t.Fatal("new subscription should be enabled")
	}
	if _, exists := subscription["secret_ciphertext"]; exists {
		t.Fatal("public subscription view leaked ciphertext")
	}
	if createdResponse := request(handler, http.MethodGet, "/v1/webhook-subscriptions", token, nil); createdResponse.Code != http.StatusOK { t.Fatalf("list: %d %s", createdResponse.Code, createdResponse.Body.String()) } else {
		body := createdResponse.Body.String()
		if strings.Contains(body, secret) || strings.Contains(body, "secret_ciphertext") || strings.Contains(body, "secret_nonce") {
			t.Fatalf("list leaked secret material: %s", body)
		}
	}
	crossTenant := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+id, otherToken, nil)
	if crossTenant.Code != http.StatusNotFound {
		t.Fatalf("cross-tenant read should be 404, got %d: %s", crossTenant.Code, crossTenant.Body.String())
	}
	if !strings.Contains(crossTenant.Body.String(), "Webhook subscription was not found") || strings.Contains(crossTenant.Body.String(), "Ingestion session") {
		t.Fatalf("cross-tenant webhook error must use the webhook contract: %s", crossTenant.Body.String())
	}

	updateBody, _ := json.Marshal(updateWebhookSubscriptionRequest{EndpointURL: "https://hooks.example.com/updated", EventTypes: []string{"ingestion.created"}, Enabled: ptrBool(false)})
	updated := request(handler, http.MethodPut, "/v1/webhook-subscriptions/"+id, token, updateBody)
	if updated.Code != http.StatusOK {
		t.Fatalf("update: %d %s", updated.Code, updated.Body.String())
	}
	disabledEvents := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+id+"/events", token, nil)
	if disabledEvents.Code != http.StatusConflict {
		t.Fatalf("disabled subscription polling should be rejected, got %d", disabledEvents.Code)
	}

	enableBody, _ := json.Marshal(updateWebhookSubscriptionRequest{EndpointURL: "https://hooks.example.com/updated", EventTypes: []string{"ingestion.created"}, Enabled: ptrBool(true)})
	enabled := request(handler, http.MethodPut, "/v1/webhook-subscriptions/"+id, token, enableBody)
	if enabled.Code != http.StatusOK {
		t.Fatalf("enable: %d %s", enabled.Code, enabled.Body.String())
	}

	rotated := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+id+"/rotate-secret", token, nil)
	if rotated.Code != http.StatusOK {
		t.Fatalf("rotate: %d %s", rotated.Code, rotated.Body.String())
	}
	rotation := decodeResponse(t, rotated)
	newSecret := rotation["secret"].(string)
	if newSecret == secret {
		t.Fatal("rotation must produce a new secret")
	}
	if rotation["previous_key_id"] != subscription["key_id"] {
		t.Fatal("rotation did not expose the prior key ID for overlap")
	}
	if rotated.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("rotation response must not be cached")
	}

	get := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+id, token, nil)
	if get.Code != http.StatusOK {
		t.Fatalf("get: %d %s", get.Code, get.Body.String())
	}
	if strings.Contains(get.Body.String(), secret) || strings.Contains(get.Body.String(), newSecret) {
		t.Fatal("GET response leaked a webhook secret")
	}
	deleted := request(handler, http.MethodDelete, "/v1/webhook-subscriptions/"+id, token, nil)
	if deleted.Code != http.StatusNoContent {
		t.Fatalf("delete: %d %s", deleted.Code, deleted.Body.String())
	}
	missing := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+id, token, nil)
	if missing.Code != http.StatusNotFound {
		t.Fatalf("deleted subscription should be hidden, got %d", missing.Code)
	}
}

func TestWebhookPollingFiltersTenantEventTypesAndSanitizesMetadata(t *testing.T) {
	server, store, tenantID, token, otherToken, _ := newWebhookTestServer(t)
	handler := server.Handler()
	created := createTestWebhookSubscription(t, handler, token, []string{"ingestion.created"})
	id := created["subscription"].(map[string]any)["subscription_id"].(string)
	now := server.clock()
	store.events[tenantID] = []WebhookEvent{
		{SchemaVersion: webhookEventSchemaVersion, ID: "33333333-3333-4333-8333-333333333333", EventType: "ingestion.created", OccurredAt: now.Add(-time.Minute), Outcome: "succeeded", Metadata: map[string]any{"result_state": "ready", "source_text": "private transcript"}},
		{SchemaVersion: webhookEventSchemaVersion, ID: "44444444-4444-4444-8444-444444444444", EventType: "asset.erasure_requested", OccurredAt: now.Add(-time.Second), Outcome: "accepted"},
	}
	store.events["22222222-2222-4222-8222-222222222222"] = []WebhookEvent{
		{ID: "55555555-5555-4555-8555-555555555555", EventType: "ingestion.created", OccurredAt: now.Add(-time.Second), Outcome: "succeeded"},
	}
	response := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+id+"/events", token, nil)
	if response.Code != http.StatusOK {
		t.Fatalf("poll events: %d %s", response.Code, response.Body.String())
	}
	body := decodeResponse(t, response)
	events := body["events"].([]any)
	if len(events) != 1 {
		t.Fatalf("expected one filtered tenant event, got %d", len(events))
	}
	first := events[0].(map[string]any)
	if first["event_type"] != "ingestion.created" || first["schema_version"] != webhookEventSchemaVersion {
		t.Fatalf("unexpected event envelope: %#v", first)
	}
	metadata := first["metadata"].(map[string]any)
	if metadata["result_state"] != "ready" {
		t.Fatalf("safe metadata was lost: %#v", metadata)
	}
	if _, leaked := metadata["source_text"]; leaked {
		t.Fatal("private transcript metadata leaked into polling response")
	}
	if body["next_cursor"] == "" {
		t.Fatal("polling response omitted its cursor")
	}
	other := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+id+"/events", otherToken, nil)
	if other.Code != http.StatusNotFound {
		t.Fatalf("cross-tenant polling should be 404, got %d", other.Code)
	}
}

func TestWebhookDeliveryTestDoesNotReturnEventPayloadOrSecret(t *testing.T) {
	server, _, _, token, _, sender := newWebhookTestServer(t)
	handler := server.Handler()
	created := createTestWebhookSubscription(t, handler, token, []string{"ingestion.created"})
	subscription := created["subscription"].(map[string]any)
	secret := created["secret"].(string)
	id := subscription["subscription_id"].(string)
	response := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+id+"/test", token, nil)
	if response.Code != http.StatusAccepted {
		t.Fatalf("test delivery: %d %s", response.Code, response.Body.String())
	}
	if sender.calls != 1 || sender.lastSecret != secret || sender.lastEvent["event_type"] != "webhook.test" {
		t.Fatal("test endpoint did not send the expected synthetic event")
	}
	if strings.Contains(response.Body.String(), secret) || strings.Contains(response.Body.String(), "customer data") || strings.Contains(response.Body.String(), "data") {
		t.Fatalf("test response leaked event content or secret: %s", response.Body.String())
	}
	if response.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("test response must not be cached")
	}
}

func TestWebhookEndpointsRequireVaultAndWriteScope(t *testing.T) {
	server, _, _, token, _, _ := newWebhookTestServer(t)
	handler := server.Handler()
	server.webhookVault = nil
	body, _ := json.Marshal(createWebhookSubscriptionRequest{EndpointURL: "https://hooks.example.com/events", EventTypes: []string{"ingestion.created"}})
	unconfigured := request(handler, http.MethodPost, "/v1/webhook-subscriptions", token, body)
	if unconfigured.Code != http.StatusServiceUnavailable {
		t.Fatalf("missing vault should fail closed, got %d", unconfigured.Code)
	}
	server.webhookVault, _ = NewWebhookSecretVault(bytes.Repeat([]byte{0x42}, 32))
	readOnlyToken := "voxpipe-webhook-read-only"
	readOnly := request(handler, http.MethodPost, "/v1/webhook-subscriptions", readOnlyToken, body)
	if readOnly.Code != http.StatusForbidden {
		t.Fatalf("read-only token should not create subscriptions, got %d", readOnly.Code)
	}
}

func ptrBool(value bool) *bool { return &value }

func TestWebhookSubscriptionLimitIsEnforced(t *testing.T) {
	server, store, tenantID, token, _, _ := newWebhookTestServer(t)
	store.webhookMu.Lock()
	for i := 0; i < maxWebhookSubscriptionsPerTenant; i++ {
		id := fmt.Sprintf("66666666-6666-4666-8666-%012d", i)
		store.subscriptions[webhookMemoryKey(tenantID, id)] = WebhookSubscription{ID: id, EndpointURL: "https://hooks.example.com/events", EventTypes: []string{"ingestion.created"}, Enabled: true}
	}
	store.webhookMu.Unlock()
	body, _ := json.Marshal(createWebhookSubscriptionRequest{EndpointURL: "https://hooks.example.com/events", EventTypes: []string{"ingestion.created"}})
	response := request(server.Handler(), http.MethodPost, "/v1/webhook-subscriptions", token, body)
	if response.Code != http.StatusTooManyRequests {
		t.Fatalf("subscription limit should return 429, got %d: %s", response.Code, response.Body.String())
	}
}


func TestWebhookDeliveryAPIEnforcesTenantAndScopeForHistoryAndReplay(t *testing.T) {
	server, store, tenantID, token, otherToken, _ := newWebhookTestServer(t)
	handler := server.Handler()
	created := createTestWebhookSubscription(t, handler, token, []string{"ingestion.created"})
	subscriptionID := created["subscription"].(map[string]any)["subscription_id"].(string)
	deliveryID := "33333333-3333-4333-8333-333333333333"
	now := time.Date(2026, 12, 26, 10, 0, 0, 0, time.UTC)
	key := webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID)
	store.deliveries[key] = WebhookDelivery{
		DeliveryID: deliveryID, EventID: "44444444-4444-4444-8444-444444444444",
		SubscriptionID: subscriptionID, State: "dead_letter", CycleNumber: 1,
		AttemptCount: 8, MaxAttempts: 8, NextAttemptAt: now, CreatedAt: now, UpdatedAt: now,
		DeadLetteredAt: &now, LastErrorCode: "WEBHOOK_REMOTE_REJECTED",
	}
	store.deliveryAttempts[key] = []WebhookDeliveryAttempt{{
		AttemptID: "55555555-5555-4555-8555-555555555555", CycleNumber: 1,
		AttemptNumber: 8, State: "dead_lettered", StartedAt: now,
	}}

	list := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries?state=dead_letter&limit=10", "voxpipe-webhook-read-only", nil)
	if list.Code != http.StatusOK {
		t.Fatalf("list deliveries: %d %s", list.Code, list.Body.String())
	}
	listed := decodeResponse(t, list)
	if len(listed["deliveries"].([]any)) != 1 {
		t.Fatalf("expected one dead-letter delivery, got %#v", listed["deliveries"])
	}

	crossTenant := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID, otherToken, nil)
	if crossTenant.Code != http.StatusNotFound {
		t.Fatalf("cross-tenant delivery read must be 404, got %d: %s", crossTenant.Code, crossTenant.Body.String())
	}
	forbiddenReplay := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", "voxpipe-webhook-read-only", nil)
	if forbiddenReplay.Code != http.StatusForbidden {
		t.Fatalf("read-only token must not replay deliveries, got %d", forbiddenReplay.Code)
	}
	crossTenantReplay := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", otherToken, nil)
	if crossTenantReplay.Code != http.StatusNotFound {
		t.Fatalf("cross-tenant replay must be 404, got %d", crossTenantReplay.Code)
	}

	replayed := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", token, nil)
	if replayed.Code != http.StatusAccepted {
		t.Fatalf("authorized replay: %d %s", replayed.Code, replayed.Body.String())
	}
	result := decodeResponse(t, replayed)["delivery"].(map[string]any)
	if result["state"] != "pending" || result["cycle_number"] != float64(2) || result["replay_count"] != float64(1) {
		t.Fatalf("replay did not create a new auditable cycle: %#v", result)
	}
	repeated := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", token, nil)
	if repeated.Code != http.StatusConflict {
		t.Fatalf("replaying a non-dead-letter delivery must conflict, got %d", repeated.Code)
	}
}


func TestWebhookDeliveryAPIEnforcesTenantAndScopeForHistoryAndReplay(t *testing.T) {
	server, store, tenantID, token, otherToken, _ := newWebhookTestServer(t)
	handler := server.Handler()
	created := createTestWebhookSubscription(t, handler, token, []string{"ingestion.created"})
	subscriptionID := created["subscription"].(map[string]any)["subscription_id"].(string)
	deliveryID := "33333333-3333-4333-8333-333333333333"
	now := time.Date(2026, 12, 26, 10, 0, 0, 0, time.UTC)
	key := webhookDeliveryMemoryKey(tenantID, subscriptionID, deliveryID)
	store.deliveries[key] = WebhookDelivery{
		DeliveryID: deliveryID, EventID: "44444444-4444-4444-8444-444444444444",
		SubscriptionID: subscriptionID, State: "dead_letter", CycleNumber: 1,
		AttemptCount: 8, MaxAttempts: 8, NextAttemptAt: now, CreatedAt: now, UpdatedAt: now,
		DeadLetteredAt: &now, LastErrorCode: "WEBHOOK_REMOTE_REJECTED",
	}
	store.deliveryAttempts[key] = []WebhookDeliveryAttempt{{
		AttemptID: "55555555-5555-4555-8555-555555555555", CycleNumber: 1,
		AttemptNumber: 8, State: "dead_lettered", StartedAt: now,
	}}

	list := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries?state=dead_letter&limit=10", "voxpipe-webhook-read-only", nil)
	if list.Code != http.StatusOK { t.Fatalf("list deliveries: %d %s", list.Code, list.Body.String()) }
	listed := decodeResponse(t, list)
	if len(listed["deliveries"].([]any)) != 1 { t.Fatalf("expected one dead-letter delivery, got %#v", listed["deliveries"]) }

	crossTenant := request(handler, http.MethodGet, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID, otherToken, nil)
	if crossTenant.Code != http.StatusNotFound { t.Fatalf("cross-tenant delivery read must be 404, got %d: %s", crossTenant.Code, crossTenant.Body.String()) }
	forbiddenReplay := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", "voxpipe-webhook-read-only", nil)
	if forbiddenReplay.Code != http.StatusForbidden { t.Fatalf("read-only token must not replay deliveries, got %d", forbiddenReplay.Code) }
	crossTenantReplay := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", otherToken, nil)
	if crossTenantReplay.Code != http.StatusNotFound { t.Fatalf("cross-tenant replay must be 404, got %d", crossTenantReplay.Code) }

	replayed := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", token, nil)
	if replayed.Code != http.StatusAccepted { t.Fatalf("authorized replay: %d %s", replayed.Code, replayed.Body.String()) }
	result := decodeResponse(t, replayed)["delivery"].(map[string]any)
	if result["state"] != "pending" || result["cycle_number"] != float64(2) || result["replay_count"] != float64(1) {
		t.Fatalf("replay did not create a new auditable cycle: %#v", result)
	}
	repeated := request(handler, http.MethodPost, "/v1/webhook-subscriptions/"+subscriptionID+"/deliveries/"+deliveryID+"/replay", token, nil)
	if repeated.Code != http.StatusConflict { t.Fatalf("replaying a non-dead-letter delivery must conflict, got %d", repeated.Code) }
}

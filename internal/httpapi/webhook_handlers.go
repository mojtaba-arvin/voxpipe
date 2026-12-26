package httpapi

import (
	"bytes"
	"context"
	"errors"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"
)

const maxWebhookCursorAge = 90 * 24 * time.Hour

type createWebhookSubscriptionRequest struct {
	EndpointURL string   `json:"endpoint_url"`
	EventTypes  []string `json:"event_types"`
}

type updateWebhookSubscriptionRequest struct {
	EndpointURL string   `json:"endpoint_url"`
	EventTypes  []string `json:"event_types"`
	Enabled     *bool    `json:"enabled"`
}

type webhookEventCursor struct {
	OccurredAt time.Time `json:"occurred_at"`
	EventID    string    `json:"event_id,omitempty"`
}

func (s *Server) webhookStore(w http.ResponseWriter) (WebhookStore, bool) {
	store, ok := s.store.(WebhookStore)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "WEBHOOKS_UNAVAILABLE", "Webhook storage is not configured")
		return nil, false
	}
	return store, true
}

func writeWebhookStoreError(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, ErrNotFound):
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Webhook subscription was not found")
	case errors.Is(err, ErrConflict):
		writeError(w, http.StatusConflict, "STATE_CONFLICT", "Webhook subscription changed or is not in the required state")
	case errors.Is(err, ErrQuotaExceeded):
		writeError(w, http.StatusTooManyRequests, "WEBHOOK_SUBSCRIPTION_LIMIT", "Tenant webhook subscription limit has been reached")
	case errors.Is(err, ErrRateLimited):
		w.Header().Set("Retry-After", "60")
		writeError(w, http.StatusTooManyRequests, "WEBHOOK_RATE_LIMITED", "Tenant webhook request rate limit is exceeded")
	default:
		writeStoreError(w, err)
	}
}

func (s *Server) requireWebhookVault(w http.ResponseWriter) bool {
	if s.webhookVault == nil {
		writeError(w, http.StatusServiceUnavailable, "WEBHOOKS_UNAVAILABLE", "Webhook secret encryption is not configured")
		return false
	}
	return true
}

func decodeWebhookJSON(w http.ResponseWriter, r *http.Request, destination any) bool {
	r.Body = http.MaxBytesReader(w, r.Body, 32*1024)
	decoder := json.NewDecoder(r.Body)
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(destination); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_REQUEST", "Request body is invalid")
		return false
	}
	if err := ensureJSONEOF(decoder); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_REQUEST", "Request body must contain one JSON object")
		return false
	}
	return true
}

func webhookSubscriptionView(value WebhookSubscription) map[string]any {
	result := map[string]any{
		"subscription_id": value.ID,
		"endpoint_url": value.EndpointURL,
		"event_types": append([]string(nil), value.EventTypes...),
		"enabled": value.Enabled,
		"key_id": value.KeyID,
		"created_at": value.CreatedAt.UTC().Format(time.RFC3339Nano),
		"updated_at": value.UpdatedAt.UTC().Format(time.RFC3339Nano),
	}
	if value.PreviousKeyID != "" {
		result["previous_key_id"] = value.PreviousKeyID
	}
	if value.PreviousValidUntil != nil {
		result["previous_key_valid_until"] = value.PreviousValidUntil.UTC().Format(time.RFC3339Nano)
	}
	return result
}

func webhookSubscriptionID(w http.ResponseWriter, r *http.Request) (string, bool) {
	id := r.PathValue("subscription_id")
	if !isUUID(id) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Webhook subscription was not found")
		return "", false
	}
	return id, true
}

func validateWebhookEndpoint(ctx context.Context, resolver WebhookIPResolver, endpoint string) (string, error) {
	if len(endpoint) == 0 || len(endpoint) > 2048 {
		return "", fmt.Errorf("endpoint URL length is invalid")
	}
	parsed, _, err := validateWebhookDestination(ctx, endpoint, resolver)
	if err != nil {
		return "", err
	}
	return parsed.String(), nil
}

func newWebhookKeyID() (string, error) {
	id, err := newUUID()
	if err != nil {
		return "", err
	}
	return "whk_" + strings.ReplaceAll(id, "-", "")[:16], nil
}

func (s *Server) createWebhookSubscription(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookWrite)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok || !s.requireWebhookVault(w) {
		return
	}
	var request createWebhookSubscriptionRequest
	if !decodeWebhookJSON(w, r, &request) {
		return
	}
	endpoint, err := validateWebhookEndpoint(r.Context(), s.webhookResolver, request.EndpointURL)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_WEBHOOK_DESTINATION", "Endpoint must be a publicly routable HTTPS destination on port 443")
		return
	}
	eventTypes, err := normalizeWebhookEventTypes(request.EventTypes)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_EVENT_TYPES", "One to ten supported, unique event types are required")
		return
	}
	existing, err := store.ListWebhookSubscriptions(r.Context(), principal.TenantID)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	if len(existing) >= maxWebhookSubscriptionsPerTenant {
		writeError(w, http.StatusTooManyRequests, "WEBHOOK_SUBSCRIPTION_LIMIT", "Tenant webhook subscription limit has been reached")
		return
	}
	subscriptionID, err := newUUID()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to create webhook subscription")
		return
	}
	keyID, err := newWebhookKeyID()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to create webhook subscription")
		return
	}
	secret, err := newWebhookSecret()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to create webhook secret")
		return
	}
	ciphertext, nonce, err := s.webhookVault.Encrypt(secret)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to protect webhook secret")
		return
	}
	subscription := WebhookSubscription{
		ID: subscriptionID, EndpointURL: endpoint, EventTypes: eventTypes, Enabled: true,
		KeyID: keyID, SecretCiphertext: ciphertext, SecretNonce: nonce,
	}
	if err := store.CreateWebhookSubscription(r.Context(), principal.TenantID, subscription); err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	now := s.clock().UTC()
	subscription.CreatedAt, subscription.UpdatedAt = now, now
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusCreated, map[string]any{
		"subscription": webhookSubscriptionView(subscription),
		"secret": secret,
	})
}

func (s *Server) listWebhookSubscriptions(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookRead)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok {
		return
	}
	values, err := store.ListWebhookSubscriptions(r.Context(), principal.TenantID)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	subscriptions := make([]map[string]any, 0, len(values))
	for _, value := range values {
		subscriptions = append(subscriptions, webhookSubscriptionView(value))
	}
	writeJSON(w, http.StatusOK, map[string]any{"subscriptions": subscriptions})
}

func (s *Server) getWebhookSubscription(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookRead)
	if !ok {
		return
	}
	id, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok {
		return
	}
	value, err := store.GetWebhookSubscription(r.Context(), principal.TenantID, id)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"subscription": webhookSubscriptionView(value)})
}

func (s *Server) updateWebhookSubscription(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookWrite)
	if !ok {
		return
	}
	id, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok {
		return
	}
	var request updateWebhookSubscriptionRequest
	if !decodeWebhookJSON(w, r, &request) {
		return
	}
	if request.Enabled == nil {
		writeError(w, http.StatusBadRequest, "INVALID_REQUEST", "enabled is required")
		return
	}
	endpoint, err := validateWebhookEndpoint(r.Context(), s.webhookResolver, request.EndpointURL)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_WEBHOOK_DESTINATION", "Endpoint must be a publicly routable HTTPS destination on port 443")
		return
	}
	eventTypes, err := normalizeWebhookEventTypes(request.EventTypes)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_EVENT_TYPES", "One to ten supported, unique event types are required")
		return
	}
	value, err := store.GetWebhookSubscription(r.Context(), principal.TenantID, id)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	value.EndpointURL, value.EventTypes, value.Enabled = endpoint, eventTypes, *request.Enabled
	if err := store.UpdateWebhookSubscription(r.Context(), principal.TenantID, value); err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	updated, err := store.GetWebhookSubscription(r.Context(), principal.TenantID, id)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"subscription": webhookSubscriptionView(updated)})
}

func (s *Server) rotateWebhookSubscriptionSecret(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookWrite)
	if !ok {
		return
	}
	id, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok || !s.requireWebhookVault(w) {
		return
	}
	if r.Body != nil {
		r.Body = http.MaxBytesReader(w, r.Body, 1024)
	}
	current, err := store.GetWebhookSubscription(r.Context(), principal.TenantID, id)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	keyID, err := newWebhookKeyID()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to rotate webhook secret")
		return
	}
	secret, err := newWebhookSecret()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to rotate webhook secret")
		return
	}
	ciphertext, nonce, err := s.webhookVault.Encrypt(secret)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to protect webhook secret")
		return
	}
	previousValidUntil := s.clock().UTC().Add(webhookRotationOverlap)
	rotated, err := store.RotateWebhookSubscriptionSecret(r.Context(), principal.TenantID, id, keyID, ciphertext, nonce, previousValidUntil)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, map[string]any{
		"subscription": webhookSubscriptionView(rotated),
		"secret": secret,
		"previous_key_id": current.KeyID,
		"previous_key_valid_until": previousValidUntil.Format(time.RFC3339Nano),
	})
}

func (s *Server) deleteWebhookSubscription(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookWrite)
	if !ok {
		return
	}
	id, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok {
		return
	}
	if err := store.DeleteWebhookSubscription(r.Context(), principal.TenantID, id); err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	w.WriteHeader(http.StatusNoContent)
}

func (s *Server) listWebhookSubscriptionEvents(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookRead)
	if !ok {
		return
	}
	id, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok {
		return
	}
	subscription, err := store.GetWebhookSubscription(r.Context(), principal.TenantID, id)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	if !subscription.Enabled {
		writeError(w, http.StatusConflict, "WEBHOOK_SUBSCRIPTION_DISABLED", "Polling is unavailable for a disabled subscription")
		return
	}
	now := s.clock().UTC()
	since, afterEventID, err := decodeWebhookEventCursor(r.URL.Query().Get("cursor"), now)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_EVENT_CURSOR", "Event cursor is invalid or expired")
		return
	}
	limit := 50
	if raw := r.URL.Query().Get("limit"); raw != "" {
		limit, err = strconv.Atoi(raw)
		if err != nil || limit < 1 || limit > 100 {
			writeError(w, http.StatusBadRequest, "INVALID_EVENT_LIMIT", "limit must be between 1 and 100")
			return
		}
	}
	events, err := store.ListTenantEvents(r.Context(), principal.TenantID, subscription.EventTypes, since, afterEventID, limit)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	nextCursor := r.URL.Query().Get("cursor")
	if len(events) > 0 {
		last := events[len(events)-1]
		nextCursor, err = encodeWebhookEventCursor(webhookEventCursor{OccurredAt: last.OccurredAt, EventID: last.ID})
		if err != nil {
			writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to encode event cursor")
			return
		}
	} else if nextCursor == "" {
		nextCursor, err = encodeWebhookEventCursor(webhookEventCursor{OccurredAt: now})
		if err != nil {
			writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to encode event cursor")
			return
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"schema_version": webhookEventSchemaVersion,
		"events": events,
		"next_cursor": nextCursor,
		"has_more": len(events) == limit,
	})
}

func (s *Server) testWebhookSubscription(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookWrite)
	if !ok {
		return
	}
	id, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookStore(w)
	if !ok || !s.requireWebhookVault(w) {
		return
	}
	subscription, err := store.GetWebhookSubscription(r.Context(), principal.TenantID, id)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	if !subscription.Enabled {
		writeError(w, http.StatusConflict, "WEBHOOK_SUBSCRIPTION_DISABLED", "Enable the subscription before testing delivery")
		return
	}
	secret, err := s.webhookVault.Decrypt(subscription.SecretCiphertext, subscription.SecretNonce)
	if err != nil {
		writeError(w, http.StatusServiceUnavailable, "WEBHOOK_SECRET_UNAVAILABLE", "Webhook secret could not be decrypted")
		return
	}
	eventID, err := newUUID()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to create test delivery")
		return
	}
	now := s.clock().UTC()
	event := map[string]any{
		"schema_version": webhookEventSchemaVersion,
		"event_id": eventID,
		"event_type": "webhook.test",
		"occurred_at": now.Format(time.RFC3339Nano),
		"data": map[string]any{"message": "VoxPipe webhook delivery test; no customer data is included."},
	}
	if err := s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "webhook.subscription.test_requested", "accepted", "", map[string]any{
		"subscription_id": id, "result_state": "requested",
	}); err != nil { writeWebhookStoreError(w, err); return }
	sender := s.webhookSender
	if sender == nil { sender = PinnedWebhookSender{Resolver: s.webhookResolver} }
	status, err := sender.Send(r.Context(), subscription.EndpointURL, subscription.KeyID, secret, event)
	if err != nil {
		_ = s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "webhook.subscription.test_failed", "rejected", "WEBHOOK_DELIVERY_FAILED", map[string]any{
			"subscription_id": id, "result_state": "failed",
		})
		writeError(w, http.StatusBadGateway, "WEBHOOK_DELIVERY_FAILED", "Test delivery failed; event content and secret are not returned")
		return
	}
	if err := s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "webhook.subscription.tested", "succeeded", "", map[string]any{
		"subscription_id": id, "result_state": "succeeded",
	}); err != nil { writeWebhookStoreError(w, err); return }
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusAccepted, map[string]any{
		"subscription_id": id,
		"event_id": eventID,
		"status": "accepted",
		"http_status": status,
	})
}

func decodeWebhookEventCursor(raw string, now time.Time) (time.Time, string, error) {
	if raw == "" {
		return now.Add(-24 * time.Hour), "", nil
	}
	if len(raw) > 512 { return time.Time{}, "", fmt.Errorf("event cursor is too large") }
	decoded, err := base64.RawURLEncoding.DecodeString(raw)
	if err != nil { return time.Time{}, "", err }
	decoder := json.NewDecoder(bytes.NewReader(decoded))
	decoder.DisallowUnknownFields()
	var cursor webhookEventCursor
	if err := decoder.Decode(&cursor); err != nil { return time.Time{}, "", err }
	if err := ensureJSONEOF(decoder); err != nil { return time.Time{}, "", err }
	if cursor.OccurredAt.IsZero() || cursor.OccurredAt.After(now.Add(5*time.Minute)) || cursor.OccurredAt.Before(now.Add(-maxWebhookCursorAge)) {
		return time.Time{}, "", fmt.Errorf("event cursor timestamp is outside the supported range")
	}
	if cursor.EventID != "" && !isUUID(cursor.EventID) { return time.Time{}, "", fmt.Errorf("event cursor id is invalid") }
	return cursor.OccurredAt.UTC(), cursor.EventID, nil
}

func encodeWebhookEventCursor(cursor webhookEventCursor) (string, error) {
	encoded, err := json.Marshal(cursor)
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(encoded), nil
}


type webhookDeliveryCursor struct {
	CreatedAt  time.Time `json:"created_at"`
	DeliveryID string    `json:"delivery_id"`
}

const maxWebhookDeliveryCursorAge = 3650 * 24 * time.Hour


func (s *Server) webhookDeliveryStore(w http.ResponseWriter) (WebhookDeliveryStore, bool) {
	store, ok := s.store.(WebhookDeliveryStore)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "WEBHOOKS_UNAVAILABLE", "Webhook delivery storage is not configured")
		return nil, false
	}
	return store, true
}

func webhookDeliveryID(w http.ResponseWriter, r *http.Request) (string, bool) {
	id := r.PathValue("delivery_id")
	if !isUUID(id) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Webhook delivery was not found")
		return "", false
	}
	return id, true
}

func decodeWebhookDeliveryCursor(raw string, now time.Time) (*WebhookDeliveryCursor, error) {
	if raw == "" {
		return nil, nil
	}
	if len(raw) > 512 {
		return nil, fmt.Errorf("delivery cursor is too large")
	}
	decoded, err := base64.RawURLEncoding.DecodeString(raw)
	if err != nil {
		return nil, err
	}
	decoder := json.NewDecoder(bytes.NewReader(decoded))
	decoder.DisallowUnknownFields()
	var cursor webhookDeliveryCursor
	if err := decoder.Decode(&cursor); err != nil {
		return nil, err
	}
	if err := ensureJSONEOF(decoder); err != nil {
		return nil, err
	}
	if cursor.CreatedAt.IsZero() || cursor.CreatedAt.After(now.Add(5*time.Minute)) ||
		cursor.CreatedAt.Before(now.Add(-maxWebhookDeliveryCursorAge)) || !isUUID(cursor.DeliveryID) {
		return nil, fmt.Errorf("delivery cursor is outside the supported range")
	}
	return &WebhookDeliveryCursor{CreatedAt: cursor.CreatedAt.UTC(), DeliveryID: cursor.DeliveryID}, nil
}

func encodeWebhookDeliveryCursor(cursor WebhookDeliveryCursor) (string, error) {
	encoded, err := json.Marshal(webhookDeliveryCursor{CreatedAt: cursor.CreatedAt.UTC(), DeliveryID: cursor.DeliveryID})
	if err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(encoded), nil
}

func (s *Server) listWebhookDeliveries(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookRead)
	if !ok {
		return
	}
	subscriptionID, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookDeliveryStore(w)
	if !ok {
		return
	}
	cursor, err := decodeWebhookDeliveryCursor(r.URL.Query().Get("cursor"), s.clock().UTC())
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_DELIVERY_CURSOR", "Delivery cursor is invalid or expired")
		return
	}
	limit := 50
	if raw := r.URL.Query().Get("limit"); raw != "" {
		limit, err = strconv.Atoi(raw)
		if err != nil || limit < 1 || limit > 100 {
			writeError(w, http.StatusBadRequest, "INVALID_DELIVERY_LIMIT", "limit must be between 1 and 100")
			return
		}
	}
	state := r.URL.Query().Get("state")
	switch state {
	case "", "pending", "leased", "succeeded", "dead_letter", "cancelled":
	default:
		writeError(w, http.StatusBadRequest, "INVALID_DELIVERY_STATE", "state is not a supported delivery state")
		return
	}
	values, err := store.ListWebhookDeliveries(r.Context(), principal.TenantID, subscriptionID, state, cursor, limit+1)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	hasMore := len(values) > limit
	if hasMore {
		values = values[:limit]
	}
	nextCursor := ""
	if len(values) > 0 {
		last := values[len(values)-1]
		nextCursor, err = encodeWebhookDeliveryCursor(WebhookDeliveryCursor{CreatedAt: last.CreatedAt, DeliveryID: last.DeliveryID})
		if err != nil {
			writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to encode delivery cursor")
			return
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"deliveries": values,
		"next_cursor": nextCursor,
		"has_more": hasMore,
	})
}

func (s *Server) getWebhookDelivery(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookRead)
	if !ok {
		return
	}
	subscriptionID, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	deliveryID, ok := webhookDeliveryID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookDeliveryStore(w)
	if !ok {
		return
	}
	detail, err := store.GetWebhookDelivery(r.Context(), principal.TenantID, subscriptionID, deliveryID)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusOK, detail)
}

func (s *Server) replayWebhookDelivery(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeWebhookWrite)
	if !ok {
		return
	}
	subscriptionID, ok := webhookSubscriptionID(w, r)
	if !ok {
		return
	}
	deliveryID, ok := webhookDeliveryID(w, r)
	if !ok {
		return
	}
	store, ok := s.webhookDeliveryStore(w)
	if !ok {
		return
	}
	delivery, err := store.ReplayWebhookDelivery(r.Context(), principal.TenantID, subscriptionID, deliveryID)
	if err != nil {
		writeWebhookStoreError(w, err)
		return
	}
	writeJSON(w, http.StatusAccepted, map[string]any{"delivery": delivery, "status": "accepted"})
}

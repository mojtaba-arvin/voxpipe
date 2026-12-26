package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"github.com/jackc/pgx/v5"
	"time"
)

const (
	webhookEventSchemaVersion = "1.0.0"
	maxWebhookSubscriptionsPerTenant = 20
)

type WebhookSubscription struct {
	ID                       string
	EndpointURL              string
	EventTypes               []string
	Enabled                  bool
	KeyID                    string
	SecretCiphertext         []byte
	SecretNonce              []byte
	PreviousKeyID            string
	PreviousSecretCiphertext []byte
	PreviousSecretNonce      []byte
	PreviousValidUntil       *time.Time
	CreatedAt                time.Time
	UpdatedAt                time.Time
}

type WebhookEvent struct {
	SchemaVersion string         `json:"schema_version"`
	ID            string         `json:"event_id"`
	DeliveryID    string         `json:"delivery_id,omitempty"`
	EventType     string         `json:"event_type"`
	OccurredAt    time.Time      `json:"occurred_at"`
	Outcome       string         `json:"outcome,omitempty"`
	SessionID     string         `json:"session_id,omitempty"`
	AssetID       string         `json:"asset_id,omitempty"`
	Metadata      map[string]any `json:"metadata,omitempty"`
}

type WebhookStore interface {
	CreateWebhookSubscription(context.Context, string, WebhookSubscription) error
	GetWebhookSubscription(context.Context, string, string) (WebhookSubscription, error)
	ListWebhookSubscriptions(context.Context, string) ([]WebhookSubscription, error)
	UpdateWebhookSubscription(context.Context, string, WebhookSubscription) error
	RotateWebhookSubscriptionSecret(context.Context, string, string, string, []byte, []byte, time.Time) (WebhookSubscription, error)
	DeleteWebhookSubscription(context.Context, string, string) error
	ListTenantEvents(context.Context, string, []string, time.Time, string, int) ([]WebhookEvent, error)
}

func (s *PostgresStore) CreateWebhookSubscription(ctx context.Context, tenantID string, subscription WebhookSubscription) error {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", tenantID+"|webhook-subscriptions"); err != nil {
		return err
	}
	var count int
	if err := tx.QueryRow(ctx, "SELECT COUNT(*) FROM webhook_subscriptions WHERE tenant_id=$1::uuid AND deleted_at IS NULL", tenantID).Scan(&count); err != nil {
		return err
	}
	if count >= maxWebhookSubscriptionsPerTenant {
		return ErrQuotaExceeded
	}
	_, err = tx.Exec(ctx, `
		INSERT INTO webhook_subscriptions (
			subscription_id, tenant_id, endpoint_url, event_types, enabled,
			key_id, secret_ciphertext, secret_nonce, created_at, updated_at
		) VALUES ($1::uuid, $2::uuid, $3, $4, true, $5, $6, $7, now(), now())
	`, subscription.ID, tenantID, subscription.EndpointURL, subscription.EventTypes,
		subscription.KeyID, subscription.SecretCiphertext, subscription.SecretNonce)
	if err != nil {
		return err
	}
	if err := insertAuditEvent(ctx, tx, tenantID, "", "", "webhook.subscription.created", "succeeded", "", map[string]any{
		"subscription_id": subscription.ID, "event_types": subscription.EventTypes,
	}); err != nil { return err }
	return tx.Commit(ctx)
}

func scanWebhookSubscription(row pgx.Row) (WebhookSubscription, error) {
	var value WebhookSubscription
	var previousValidUntil *time.Time
	err := row.Scan(
		&value.ID, &value.EndpointURL, &value.EventTypes, &value.Enabled, &value.KeyID,
		&value.SecretCiphertext, &value.SecretNonce, &value.PreviousKeyID,
		&value.PreviousSecretCiphertext, &value.PreviousSecretNonce, &previousValidUntil,
		&value.CreatedAt, &value.UpdatedAt,
	)
	value.PreviousValidUntil = previousValidUntil
	if errors.Is(err, pgx.ErrNoRows) { return WebhookSubscription{}, ErrNotFound }
	return value, err
}

const webhookSubscriptionSelect = `
	SELECT subscription_id::text, endpoint_url, event_types, enabled, key_id,
	       secret_ciphertext, secret_nonce, COALESCE(previous_key_id, ''),
	       COALESCE(previous_secret_ciphertext, ''::bytea),
	       COALESCE(previous_secret_nonce, ''::bytea), previous_valid_until,
	       created_at, updated_at
	FROM webhook_subscriptions
	WHERE tenant_id=$1::uuid AND subscription_id=$2::uuid AND deleted_at IS NULL
`

func (s *PostgresStore) GetWebhookSubscription(ctx context.Context, tenantID, subscriptionID string) (WebhookSubscription, error) {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil { return WebhookSubscription{}, err }
	defer tx.Rollback(ctx)
	value, err := scanWebhookSubscription(tx.QueryRow(ctx, webhookSubscriptionSelect, tenantID, subscriptionID))
	if err != nil { return WebhookSubscription{}, err }
	if err := tx.Commit(ctx); err != nil { return WebhookSubscription{}, err }
	return value, nil
}

func (s *PostgresStore) ListWebhookSubscriptions(ctx context.Context, tenantID string) ([]WebhookSubscription, error) {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
		SELECT subscription_id::text, endpoint_url, event_types, enabled, key_id,
		       ''::bytea, ''::bytea, '', ''::bytea, ''::bytea, NULL::timestamptz,
		       created_at, updated_at
		FROM webhook_subscriptions
		WHERE tenant_id=$1::uuid AND deleted_at IS NULL
		ORDER BY created_at DESC, subscription_id
		LIMIT 100
	`, tenantID)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	values := make([]WebhookSubscription, 0)
	for rows.Next() {
		value, scanErr := scanWebhookSubscription(rows)
		if scanErr != nil {
			return nil, scanErr
		}
		values = append(values, value)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return values, nil
}

func cancelWebhookDeliveries(ctx context.Context, tx pgx.Tx, tenantID, subscriptionID, reasonCode string, eventTypes []string, cancelAll bool) error {
	_, err := tx.Exec(ctx, `
		WITH cancelled AS (
			UPDATE webhook_deliveries d
			SET state='cancelled', cancelled_at=now(), lease_owner=NULL, lease_expires_at=NULL,
			    last_error_code=$3, updated_at=now()
			FROM ingestion_audit_events e
			WHERE d.tenant_id=$1::uuid AND d.subscription_id=$2::uuid
			  AND d.state IN ('pending','leased')
			  AND e.tenant_id=d.tenant_id AND e.event_id=d.event_id
			  AND ($4::boolean OR NOT (e.event_type = ANY($5::text[])))
			RETURNING d.delivery_id
		)
		UPDATE webhook_delivery_attempts a
		SET state='cancelled', error_code=$3, completed_at=now()
		FROM cancelled c
		WHERE a.tenant_id=$1::uuid AND a.delivery_id=c.delivery_id AND a.state='started'
	`, tenantID, subscriptionID, reasonCode, cancelAll, eventTypes)
	return err
}

func (s *PostgresStore) UpdateWebhookSubscription(ctx context.Context, tenantID string, subscription WebhookSubscription) error {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	var previousEnabled bool
	err = tx.QueryRow(ctx, `
		SELECT enabled FROM webhook_subscriptions
		WHERE tenant_id=$1::uuid AND subscription_id=$2::uuid AND deleted_at IS NULL
		FOR UPDATE
	`, tenantID, subscription.ID).Scan(&previousEnabled)
	if errors.Is(err, pgx.ErrNoRows) {
		return ErrNotFound
	}
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `
		UPDATE webhook_subscriptions
		SET endpoint_url=$1, event_types=$2, enabled=$3,
		    disabled_at=CASE WHEN $3 THEN NULL ELSE COALESCE(disabled_at, now()) END,
		    updated_at=now()
		WHERE tenant_id=$4::uuid AND subscription_id=$5::uuid AND deleted_at IS NULL
	`, subscription.EndpointURL, subscription.EventTypes, subscription.Enabled, tenantID, subscription.ID)
	if err != nil {
		return err
	}
	if !subscription.Enabled {
		if err := cancelWebhookDeliveries(ctx, tx, tenantID, subscription.ID, "WEBHOOK_SUBSCRIPTION_DISABLED", nil, true); err != nil {
			return err
		}
	} else {
		if err := cancelWebhookDeliveries(ctx, tx, tenantID, subscription.ID, "WEBHOOK_EVENT_TYPE_UNSUBSCRIBED", subscription.EventTypes, false); err != nil {
			return err
		}
	}
	eventType := "webhook.subscription.updated"
	if previousEnabled && !subscription.Enabled {
		eventType = "webhook.subscription.disabled"
	}
	if !previousEnabled && subscription.Enabled {
		eventType = "webhook.subscription.enabled"
	}
	if err := insertAuditEvent(ctx, tx, tenantID, "", "", eventType, "succeeded", "", map[string]any{
		"subscription_id": subscription.ID, "event_types": subscription.EventTypes,
	}); err != nil { return err }
	return tx.Commit(ctx)
}

func (s *PostgresStore) RotateWebhookSubscriptionSecret(ctx context.Context, tenantID, subscriptionID, keyID string, ciphertext, nonce []byte, previousValidUntil time.Time) (WebhookSubscription, error) {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil { return WebhookSubscription{}, err }
	defer tx.Rollback(ctx)
	_, err = tx.Exec(ctx, `
		UPDATE webhook_subscriptions
		SET previous_key_id=key_id, previous_secret_ciphertext=secret_ciphertext,
		    previous_secret_nonce=secret_nonce, previous_valid_until=$1,
		    key_id=$2, secret_ciphertext=$3, secret_nonce=$4, updated_at=now()
		WHERE tenant_id=$5::uuid AND subscription_id=$6::uuid AND deleted_at IS NULL
	`, previousValidUntil, keyID, ciphertext, nonce, tenantID, subscriptionID)
	if err != nil { return WebhookSubscription{}, err }
	value, err := scanWebhookSubscription(tx.QueryRow(ctx, webhookSubscriptionSelect, tenantID, subscriptionID))
	if err != nil { return WebhookSubscription{}, err }
	if err := insertAuditEvent(ctx, tx, tenantID, "", "", "webhook.subscription.secret_rotated", "succeeded", "", map[string]any{
		"subscription_id": subscriptionID, "key_id": keyID,
		"previous_valid_until": previousValidUntil.UTC().Format(time.RFC3339),
	}); err != nil { return WebhookSubscription{}, err }
	if err := tx.Commit(ctx); err != nil { return WebhookSubscription{}, err }
	return value, nil
}

func (s *PostgresStore) DeleteWebhookSubscription(ctx context.Context, tenantID, subscriptionID string) error {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil { return err }
	defer tx.Rollback(ctx)
	tag, err := tx.Exec(ctx, `
		UPDATE webhook_subscriptions
		SET enabled=false, disabled_at=COALESCE(disabled_at, now()),
		    deleted_at=now(), updated_at=now()
		WHERE tenant_id=$1::uuid AND subscription_id=$2::uuid AND deleted_at IS NULL
	`, tenantID, subscriptionID)
	if err != nil { return err }
	if tag.RowsAffected() != 1 { return ErrNotFound }
	if err := cancelWebhookDeliveries(ctx, tx, tenantID, subscriptionID, "WEBHOOK_SUBSCRIPTION_DELETED", nil, true); err != nil {
		return err
	}
	if err := insertAuditEvent(ctx, tx, tenantID, "", "", "webhook.subscription.deleted", "succeeded", "", map[string]any{
		"subscription_id": subscriptionID,
	}); err != nil { return err }
	return tx.Commit(ctx)
}
func (s *PostgresStore) ListTenantEvents(ctx context.Context, tenantID string, eventTypes []string, since time.Time, afterEventID string, limit int) ([]WebhookEvent, error) {
	if limit < 1 || limit > 100 {
		return nil, fmt.Errorf("event polling limit must be between 1 and 100")
	}
	normalizedTypes, err := normalizeWebhookEventTypes(eventTypes)
	if err != nil {
		return nil, err
	}
	if afterEventID != "" && !isUUID(afterEventID) {
		return nil, fmt.Errorf("event cursor is invalid")
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
		SELECT event_id::text, event_type, occurred_at, outcome,
		       COALESCE(session_id::text,''), COALESCE(asset_id::text,''), metadata
		FROM ingestion_audit_events
		WHERE tenant_id=$1::uuid AND event_type = ANY($2::text[])
		  AND (occurred_at > $3 OR (occurred_at = $3 AND ($4::text = '' OR event_id > NULLIF($4, '')::uuid)))
		ORDER BY occurred_at, event_id
		LIMIT $5
	`, tenantID, normalizedTypes, since, afterEventID, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	values := make([]WebhookEvent, 0)
	for rows.Next() {
		var value WebhookEvent
		var metadata []byte
		if err := rows.Scan(&value.ID, &value.EventType, &value.OccurredAt, &value.Outcome, &value.SessionID, &value.AssetID, &metadata); err != nil {
			return nil, err
		}
		value.SchemaVersion = webhookEventSchemaVersion
		if len(metadata) > 0 {
			if err := json.Unmarshal(metadata, &value.Metadata); err != nil {
				return nil, err
			}
		}
		value.Metadata = sanitizeAuditMetadata(value.Metadata)
		values = append(values, value)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return values, nil
}

package httpapi

import (
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"math/big"
	"time"

	"github.com/jackc/pgx/v5"
)

const (
	defaultWebhookDeliveryMaxAttempts = 8
	maxWebhookDeliveryLease = 2 * time.Minute
	minWebhookDeliveryLease = 5 * time.Second
	maxWebhookDeliveryBackoff = time.Hour
)

type WebhookDelivery struct {
	DeliveryID       string     `json:"delivery_id"`
	EventID          string     `json:"event_id"`
	SubscriptionID   string     `json:"subscription_id"`
	State            string     `json:"state"`
	CycleNumber      int        `json:"cycle_number"`
	AttemptCount     int        `json:"attempt_count"`
	MaxAttempts      int        `json:"max_attempts"`
	ReplayCount      int        `json:"replay_count"`
	NextAttemptAt    time.Time  `json:"next_attempt_at"`
	LastHTTPStatus   *int       `json:"last_http_status,omitempty"`
	LastErrorCode    string     `json:"last_error_code,omitempty"`
	CreatedAt        time.Time  `json:"created_at"`
	UpdatedAt        time.Time  `json:"updated_at"`
	DeliveredAt      *time.Time `json:"delivered_at,omitempty"`
	DeadLetteredAt   *time.Time `json:"dead_lettered_at,omitempty"`
	CancelledAt      *time.Time `json:"cancelled_at,omitempty"`
}

type WebhookDeliveryAttempt struct {
	AttemptID         string     `json:"attempt_id"`
	CycleNumber       int        `json:"cycle_number"`
	AttemptNumber     int        `json:"attempt_number"`
	State             string     `json:"state"`
	HTTPStatus        *int       `json:"http_status,omitempty"`
	ErrorCode         string     `json:"error_code,omitempty"`
	RetryAfterSeconds *int       `json:"retry_after_seconds,omitempty"`
	StartedAt         time.Time  `json:"started_at"`
	CompletedAt       *time.Time `json:"completed_at,omitempty"`
}

type WebhookDeliveryDetail struct {
	Delivery WebhookDelivery          `json:"delivery"`
	Attempts []WebhookDeliveryAttempt `json:"attempts"`
}

type WebhookDeliveryCursor struct {
	CreatedAt  time.Time `json:"created_at"`
	DeliveryID string    `json:"delivery_id"`
}

type WebhookDeliveryJob struct {
	TenantID         string
	DeliveryID       string
	EventID          string
	SubscriptionID   string
	AttemptID        string
	WorkerID         string
	CycleNumber      int
	AttemptNumber    int
	MaxAttempts      int
	EndpointURL      string
	KeyID            string
	SecretCiphertext []byte
	SecretNonce      []byte
	Event            WebhookEvent
}

type WebhookDeliveryResult struct {
	Delivered  bool
	Retryable  bool
	HTTPStatus int
	ErrorCode  string
	RetryAfter time.Duration
}

type WebhookDeliveryStore interface {
	ListWebhookDeliveries(context.Context, string, string, string, *WebhookDeliveryCursor, int) ([]WebhookDelivery, error)
	GetWebhookDelivery(context.Context, string, string, string) (WebhookDeliveryDetail, error)
	ReplayWebhookDelivery(context.Context, string, string, string) (WebhookDelivery, error)
}

type WebhookDeliveryWorkerStore interface {
	ClaimNextWebhookDelivery(context.Context, string, string, time.Duration) (*WebhookDeliveryJob, error)
	CompleteWebhookDelivery(context.Context, string, string, string, WebhookDeliveryResult) error
	PruneWebhookDeliveries(context.Context, string, int, int) (int64, error)
}

func scanWebhookDelivery(row pgx.Row) (WebhookDelivery, error) {
	var value WebhookDelivery
	var lastStatus *int
	var deliveredAt, deadLetteredAt, cancelledAt *time.Time
	err := row.Scan(
		&value.DeliveryID, &value.EventID, &value.SubscriptionID, &value.State,
		&value.CycleNumber, &value.AttemptCount, &value.MaxAttempts, &value.ReplayCount,
		&value.NextAttemptAt, &lastStatus, &value.LastErrorCode, &value.CreatedAt,
		&value.UpdatedAt, &deliveredAt, &deadLetteredAt, &cancelledAt,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return WebhookDelivery{}, ErrNotFound
	}
	value.LastHTTPStatus = lastStatus
	value.DeliveredAt, value.DeadLetteredAt, value.CancelledAt = deliveredAt, deadLetteredAt, cancelledAt
	return value, err
}

const webhookDeliveryEventSchemaVersion = "1.1.0"

const webhookDeliverySelect = "SELECT delivery_id::text,event_id::text,subscription_id::text,state," +
	"cycle_number,attempt_count,max_attempts,replay_count,next_attempt_at,last_http_status," +
	"COALESCE(last_error_code,''),created_at,updated_at,delivered_at,dead_lettered_at,cancelled_at " +
	"FROM webhook_deliveries"

func (s *PostgresStore) ClaimNextWebhookDelivery(ctx context.Context, tenantID, workerID string, lease time.Duration) (*WebhookDeliveryJob, error) {
	if !isUUID(tenantID) || !isUUID(workerID) {
		return nil, fmt.Errorf("tenant and worker IDs must be UUIDs")
	}
	if lease < minWebhookDeliveryLease || lease > maxWebhookDeliveryLease {
		return nil, fmt.Errorf("webhook delivery lease is outside the allowed range")
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)

	// A crashed worker leaves a started attempt. Mark it explicitly before
	// reclaiming the lease so the attempt history explains duplicate-safe retries.
	_, err = tx.Exec(ctx, "UPDATE webhook_delivery_attempts a SET state='lease_expired'," +
		"error_code='WORKER_LEASE_EXPIRED',completed_at=now() " +
		"FROM webhook_deliveries d WHERE a.tenant_id=$1::uuid AND a.delivery_id=d.delivery_id " +
		"AND d.tenant_id=$1::uuid AND d.state='leased' AND d.lease_expires_at<=now() " +
		"AND a.cycle_number=d.cycle_number AND a.attempt_number=d.attempt_count AND a.state='started'", tenantID)
	if err != nil {
		return nil, err
	}
	_, err = tx.Exec(ctx, "UPDATE webhook_deliveries SET state='dead_letter',dead_lettered_at=now()," +
		"lease_owner=NULL,lease_expires_at=NULL,last_error_code='WEBHOOK_RETRY_BUDGET_EXHAUSTED',updated_at=now() " +
		"WHERE tenant_id=$1::uuid AND state='leased' AND lease_expires_at<=now() AND attempt_count>=max_attempts", tenantID)
	if err != nil {
		return nil, err
	}

	var deliveryID, eventID, subscriptionID string
	var cycleNumber, attemptNumber, maxAttempts int
	err = tx.QueryRow(ctx,
		"WITH candidate AS ("+
			" SELECT d.delivery_id FROM webhook_deliveries d "+
			" JOIN webhook_subscriptions s ON s.tenant_id=d.tenant_id AND s.subscription_id=d.subscription_id "+
			" WHERE d.tenant_id=$1::uuid AND s.enabled=true AND s.deleted_at IS NULL "+
			" AND d.attempt_count<d.max_attempts "+
			" AND ((d.state='pending' AND d.next_attempt_at<=now()) OR (d.state='leased' AND d.lease_expires_at<=now())) "+
			" ORDER BY d.next_attempt_at,d.created_at,d.delivery_id FOR UPDATE OF d SKIP LOCKED LIMIT 1"+
		") UPDATE webhook_deliveries d SET state='leased',lease_owner=$2::uuid,"+
			"lease_expires_at=now()+make_interval(secs => $3::double precision),"+
			"attempt_count=d.attempt_count+1,last_attempt_at=now(),updated_at=now() "+
			"FROM candidate c WHERE d.tenant_id=$1::uuid AND d.delivery_id=c.delivery_id "+
			"RETURNING d.delivery_id::text,d.event_id::text,d.subscription_id::text,d.cycle_number,d.attempt_count,d.max_attempts",
		tenantID, workerID, lease.Seconds(),
	).Scan(&deliveryID, &eventID, &subscriptionID, &cycleNumber, &attemptNumber, &maxAttempts)
	if errors.Is(err, pgx.ErrNoRows) {
		if err := tx.Commit(ctx); err != nil {
			return nil, err
		}
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	attemptID, err := newUUID()
	if err != nil {
		return nil, err
	}
	_, err = tx.Exec(ctx, "INSERT INTO webhook_delivery_attempts " +
		"(attempt_id,tenant_id,delivery_id,cycle_number,attempt_number,worker_id,state) " +
		"VALUES ($1::uuid,$2::uuid,$3::uuid,$4,$5,$6::uuid,'started')",
		attemptID, tenantID, deliveryID, cycleNumber, attemptNumber, workerID)
	if err != nil {
		return nil, err
	}

	job := &WebhookDeliveryJob{
		TenantID: tenantID, DeliveryID: deliveryID, EventID: eventID,
		SubscriptionID: subscriptionID, AttemptID: attemptID, WorkerID: workerID,
		CycleNumber: cycleNumber, AttemptNumber: attemptNumber, MaxAttempts: maxAttempts,
	}
	var metadata []byte
	err = tx.QueryRow(ctx,
		"SELECT s.endpoint_url,s.key_id,s.secret_ciphertext,s.secret_nonce,"+
			"a.event_type,a.occurred_at,a.outcome,COALESCE(a.session_id::text,''),"+
			"COALESCE(a.asset_id::text,''),a.metadata "+
			"FROM webhook_subscriptions s JOIN ingestion_audit_events a "+
			"ON a.tenant_id=s.tenant_id AND a.event_id=$3::uuid "+
			"WHERE s.tenant_id=$1::uuid AND s.subscription_id=$2::uuid "+
			"AND s.enabled=true AND s.deleted_at IS NULL",
		tenantID, subscriptionID, eventID,
	).Scan(
		&job.EndpointURL, &job.KeyID, &job.SecretCiphertext, &job.SecretNonce,
		&job.Event.EventType, &job.Event.OccurredAt, &job.Event.Outcome,
		&job.Event.SessionID, &job.Event.AssetID, &metadata,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		_, _ = tx.Exec(ctx, "UPDATE webhook_delivery_attempts SET state='cancelled'," +
			"error_code='WEBHOOK_SUBSCRIPTION_UNAVAILABLE',completed_at=now() " +
			"WHERE tenant_id=$1::uuid AND attempt_id=$2::uuid AND state='started'", tenantID, attemptID)
		_, _ = tx.Exec(ctx, "UPDATE webhook_deliveries SET state='cancelled',cancelled_at=now()," +
			"lease_owner=NULL,lease_expires_at=NULL,last_error_code='WEBHOOK_SUBSCRIPTION_UNAVAILABLE',updated_at=now() " +
			"WHERE tenant_id=$1::uuid AND delivery_id=$2::uuid", tenantID, deliveryID)
		if err := tx.Commit(ctx); err != nil {
			return nil, err
		}
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	job.Event.SchemaVersion = webhookDeliveryEventSchemaVersion
	job.Event.ID = eventID
	job.Event.DeliveryID = deliveryID
	if len(metadata) > 0 {
		if err := json.Unmarshal(metadata, &job.Event.Metadata); err != nil {
			return nil, err
		}
	}
	job.Event.Metadata = sanitizeAuditMetadata(job.Event.Metadata)
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return job, nil
}

func (s *PostgresStore) CompleteWebhookDelivery(ctx context.Context, tenantID, workerID, attemptID string, result WebhookDeliveryResult) error {
	if !isUUID(tenantID) || !isUUID(workerID) || !isUUID(attemptID) {
		return fmt.Errorf("tenant, worker and attempt IDs must be UUIDs")
	}
	if result.HTTPStatus != 0 && (result.HTTPStatus < 100 || result.HTTPStatus > 599) {
		return fmt.Errorf("webhook HTTP status is invalid")
	}
	if result.Delivered && (result.Retryable || result.ErrorCode != "") {
		return fmt.Errorf("successful webhook result cannot include failure fields")
	}
	if !result.Delivered && result.ErrorCode == "" {
		result.ErrorCode = "WEBHOOK_DELIVERY_FAILED"
	}
	if result.RetryAfter < 0 {
		result.RetryAfter = 0
	}
	if result.RetryAfter > maxWebhookDeliveryBackoff {
		result.RetryAfter = maxWebhookDeliveryBackoff
	}
	result.ErrorCode = sanitizeAuditErrorCode(result.ErrorCode)

	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	var deliveryID string
	var cycleNumber, attemptNumber, maxAttempts int
	err = tx.QueryRow(ctx, "SELECT delivery_id::text,cycle_number,attempt_count,max_attempts " +
		"FROM webhook_deliveries WHERE tenant_id=$1::uuid AND lease_owner=$2::uuid " +
		"AND state='leased' AND lease_expires_at>now() " +
		"AND EXISTS (SELECT 1 FROM webhook_delivery_attempts a WHERE a.tenant_id=$1::uuid " +
		"AND a.delivery_id=webhook_deliveries.delivery_id AND a.attempt_id=$3::uuid " +
		"AND a.worker_id=$2::uuid AND a.state='started') FOR UPDATE",
		tenantID, workerID, attemptID,
	).Scan(&deliveryID, &cycleNumber, &attemptNumber, &maxAttempts)
	if errors.Is(err, pgx.ErrNoRows) {
		return ErrLeaseLost
	}
	if err != nil {
		return err
	}

	attemptState := "succeeded"
	nextState := "succeeded"
	var retryDelay time.Duration
	if result.Delivered {
		result.ErrorCode = ""
	} else if result.Retryable && attemptNumber < maxAttempts {
		attemptState = "retry_scheduled"
		nextState = "pending"
		retryDelay = webhookDeliveryRetryDelay(attemptNumber, result.RetryAfter)
	} else {
		attemptState = "dead_lettered"
		nextState = "dead_letter"
	}
	var httpStatus any
	if result.HTTPStatus != 0 {
		httpStatus = result.HTTPStatus
	}
	var retrySeconds any
	if retryDelay > 0 {
		retrySeconds = int(math.Ceil(retryDelay.Seconds()))
	}
	_, err = tx.Exec(ctx, "UPDATE webhook_delivery_attempts SET state=$1,http_status=$2,error_code=NULLIF($3,'')," +
		"retry_after_seconds=$4,completed_at=now() WHERE tenant_id=$5::uuid AND attempt_id=$6::uuid " +
		"AND delivery_id=$7::uuid AND worker_id=$8::uuid AND state='started'",
		attemptState, httpStatus, result.ErrorCode, retrySeconds, tenantID, attemptID, deliveryID, workerID)
	if err != nil {
		return err
	}

	switch nextState {
	case "succeeded":
		_, err = tx.Exec(ctx, "UPDATE webhook_deliveries SET state='succeeded',delivered_at=now()," +
			"lease_owner=NULL,lease_expires_at=NULL,last_http_status=$1,last_error_code=NULL,updated_at=now() " +
			"WHERE tenant_id=$2::uuid AND delivery_id=$3::uuid", httpStatus, tenantID, deliveryID)
	case "pending":
		_, err = tx.Exec(ctx, "UPDATE webhook_deliveries SET state='pending',next_attempt_at=now()+make_interval(secs => $1::double precision)," +
			"lease_owner=NULL,lease_expires_at=NULL,last_http_status=$2,last_error_code=$3,updated_at=now() " +
			"WHERE tenant_id=$4::uuid AND delivery_id=$5::uuid", retryDelay.Seconds(), httpStatus, result.ErrorCode, tenantID, deliveryID)
	case "dead_letter":
		_, err = tx.Exec(ctx, "UPDATE webhook_deliveries SET state='dead_letter',dead_lettered_at=now()," +
			"lease_owner=NULL,lease_expires_at=NULL,last_http_status=$1,last_error_code=$2,updated_at=now() " +
			"WHERE tenant_id=$3::uuid AND delivery_id=$4::uuid", httpStatus, result.ErrorCode, tenantID, deliveryID)
	}
	if err != nil {
		return err
	}
	if nextState == "dead_letter" {
		if err := insertAuditEvent(ctx, tx, tenantID, "", "", "webhook.delivery.dead_lettered", "rejected", result.ErrorCode, map[string]any{
			"delivery_id": deliveryID, "attempt_id": attemptID, "cycle_number": cycleNumber,
			"attempt_count": attemptNumber, "http_status": result.HTTPStatus,
		}); err != nil {
			return err
		}
	}
	return tx.Commit(ctx)
}

func webhookDeliveryRetryDelay(attempt int, retryAfter time.Duration) time.Duration {
	if attempt < 1 {
		attempt = 1
	}
	exponent := attempt - 1
	if exponent > 10 {
		exponent = 10
	}
	delay := 5 * time.Second * time.Duration(1<<exponent)
	if delay > maxWebhookDeliveryBackoff {
		delay = maxWebhookDeliveryBackoff
	}
	// Apply bounded ±20% cryptographic jitter so a tenant-wide failure does
	// not synchronize every delivery retry into the same burst.
	jitterWindow := int64(delay / 5)
	if jitterWindow > 0 {
		span := big.NewInt(jitterWindow*2 + 1)
		if offset, err := rand.Int(rand.Reader, span); err == nil {
			delay += time.Duration(offset.Int64()-jitterWindow)
		}
	}
	if delay < 0 {
		delay = 0
	}
	// Retry-After is a lower bound: never retry earlier than the receiver asks.
	if retryAfter > delay {
		delay = retryAfter
	}
	if delay > maxWebhookDeliveryBackoff {
		delay = maxWebhookDeliveryBackoff
	}
	return delay
}

func (s *PostgresStore) ListWebhookDeliveries(ctx context.Context, tenantID, subscriptionID, state string, cursor *WebhookDeliveryCursor, limit int) ([]WebhookDelivery, error) {
	if !isUUID(tenantID) || !isUUID(subscriptionID) {
		return nil, fmt.Errorf("tenant and subscription IDs must be UUIDs")
	}
	if limit < 1 || limit > 101 {
		return nil, fmt.Errorf("webhook delivery limit must be between 1 and 101")
	}
	switch state {
	case "", "pending", "leased", "succeeded", "dead_letter", "cancelled":
	default:
		return nil, fmt.Errorf("webhook delivery state filter is invalid")
	}
	if cursor != nil && (cursor.CreatedAt.IsZero() || !isUUID(cursor.DeliveryID)) {
		return nil, fmt.Errorf("webhook delivery cursor is invalid")
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	var exists bool
	err = tx.QueryRow(ctx, "SELECT EXISTS(SELECT 1 FROM webhook_subscriptions WHERE tenant_id=$1::uuid " +
		"AND subscription_id=$2::uuid)", tenantID, subscriptionID).Scan(&exists)
	if err != nil {
		return nil, err
	}
	if !exists {
		return nil, ErrNotFound
	}
	var cursorAt any
	var cursorID any
	if cursor != nil {
		cursorAt, cursorID = cursor.CreatedAt, cursor.DeliveryID
	}
	rows, err := tx.Query(ctx, webhookDeliverySelect+
		" WHERE tenant_id=$1::uuid AND subscription_id=$2::uuid AND ($3='' OR state=$3) "+
		"AND ($4::timestamptz IS NULL OR (created_at,delivery_id)<($4::timestamptz,$5::uuid)) "+
		"ORDER BY created_at DESC,delivery_id DESC LIMIT $6",
		tenantID, subscriptionID, state, cursorAt, cursorID, limit)
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	values := make([]WebhookDelivery, 0, limit)
	for rows.Next() {
		value, scanErr := scanWebhookDelivery(rows)
		if scanErr != nil {
			return nil, scanErr
		}
		values = append(values, value)
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	rows.Close()
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return values, nil
}

func (s *PostgresStore) GetWebhookDelivery(ctx context.Context, tenantID, subscriptionID, deliveryID string) (WebhookDeliveryDetail, error) {
	if !isUUID(tenantID) || !isUUID(subscriptionID) || !isUUID(deliveryID) {
		return WebhookDeliveryDetail{}, ErrNotFound
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return WebhookDeliveryDetail{}, err
	}
	defer tx.Rollback(ctx)
	delivery, err := scanWebhookDelivery(tx.QueryRow(ctx, webhookDeliverySelect+
		" WHERE tenant_id=$1::uuid AND subscription_id=$2::uuid AND delivery_id=$3::uuid",
		tenantID, subscriptionID, deliveryID))
	if err != nil {
		return WebhookDeliveryDetail{}, err
	}
	rows, err := tx.Query(ctx, "SELECT attempt_id::text,cycle_number,attempt_number,state,http_status,"+
		"COALESCE(error_code,''),retry_after_seconds,started_at,completed_at "+
		"FROM webhook_delivery_attempts WHERE tenant_id=$1::uuid AND delivery_id=$2::uuid "+
		"ORDER BY cycle_number,attempt_number", tenantID, deliveryID)
	if err != nil {
		return WebhookDeliveryDetail{}, err
	}
	defer rows.Close()
	attempts := make([]WebhookDeliveryAttempt, 0)
	for rows.Next() {
		var value WebhookDeliveryAttempt
		var status, retrySeconds *int
		var completedAt *time.Time
		if err := rows.Scan(&value.AttemptID, &value.CycleNumber, &value.AttemptNumber, &value.State,
			&status, &value.ErrorCode, &retrySeconds, &value.StartedAt, &completedAt); err != nil {
			return WebhookDeliveryDetail{}, err
		}
		value.HTTPStatus, value.RetryAfterSeconds, value.CompletedAt = status, retrySeconds, completedAt
		attempts = append(attempts, value)
	}
	if err := rows.Err(); err != nil {
		return WebhookDeliveryDetail{}, err
	}
	rows.Close()
	if err := tx.Commit(ctx); err != nil {
		return WebhookDeliveryDetail{}, err
	}
	return WebhookDeliveryDetail{Delivery: delivery, Attempts: attempts}, nil
}

func (s *PostgresStore) ReplayWebhookDelivery(ctx context.Context, tenantID, subscriptionID, deliveryID string) (WebhookDelivery, error) {
	if !isUUID(tenantID) || !isUUID(subscriptionID) || !isUUID(deliveryID) {
		return WebhookDelivery{}, ErrNotFound
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return WebhookDelivery{}, err
	}
	defer tx.Rollback(ctx)
	var state string
	var enabled bool
	err = tx.QueryRow(ctx, "SELECT d.state,s.enabled FROM webhook_deliveries d "+
		"JOIN webhook_subscriptions s ON s.tenant_id=d.tenant_id AND s.subscription_id=d.subscription_id "+
		"WHERE d.tenant_id=$1::uuid AND d.subscription_id=$2::uuid AND d.delivery_id=$3::uuid "+
		"AND s.deleted_at IS NULL FOR UPDATE OF d,s", tenantID, subscriptionID, deliveryID).Scan(&state, &enabled)
	if errors.Is(err, pgx.ErrNoRows) {
		return WebhookDelivery{}, ErrNotFound
	}
	if err != nil {
		return WebhookDelivery{}, err
	}
	if state != "dead_letter" || !enabled {
		return WebhookDelivery{}, ErrConflict
	}
	_, err = tx.Exec(ctx, "UPDATE webhook_deliveries SET state='pending',cycle_number=cycle_number+1,"+
		"attempt_count=0,replay_count=replay_count+1,next_attempt_at=now(),dead_lettered_at=NULL,"+
		"lease_owner=NULL,lease_expires_at=NULL,last_http_status=NULL,last_error_code=NULL,updated_at=now() "+
		"WHERE tenant_id=$1::uuid AND subscription_id=$2::uuid AND delivery_id=$3::uuid",
		tenantID, subscriptionID, deliveryID)
	if err != nil {
		return WebhookDelivery{}, err
	}
	if err := insertAuditEvent(ctx, tx, tenantID, "", "", "webhook.delivery.replayed", "accepted", "", map[string]any{
		"delivery_id": deliveryID, "subscription_id": subscriptionID,
	}); err != nil {
		return WebhookDelivery{}, err
	}
	if err := tx.Commit(ctx); err != nil {
		return WebhookDelivery{}, err
	}
	detail, err := s.GetWebhookDelivery(ctx, tenantID, subscriptionID, deliveryID)
	return detail.Delivery, err
}


// PruneWebhookDeliveries removes only terminal delivery records older than the
// configured retention window. Pending and leased work is never eligible.
func (s *PostgresStore) PruneWebhookDeliveries(ctx context.Context, tenantID string, retentionDays, limit int) (int64, error) {
	if !isUUID(tenantID) {
		return 0, fmt.Errorf("tenant ID must be a UUID")
	}
	if retentionDays < 1 || retentionDays > 3650 {
		return 0, fmt.Errorf("webhook delivery retention must be between 1 and 3650 days")
	}
	if limit < 1 || limit > 10000 {
		return 0, fmt.Errorf("webhook delivery prune limit must be between 1 and 10000")
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return 0, err
	}
	defer tx.Rollback(ctx)
	tag, err := tx.Exec(ctx, `
		WITH expired AS (
			SELECT delivery_id
			FROM webhook_deliveries
			WHERE tenant_id=$1::uuid
			  AND state IN ('succeeded','dead_letter','cancelled')
			  AND COALESCE(delivered_at,dead_lettered_at,cancelled_at) < now()-make_interval(days => $2)
			ORDER BY COALESCE(delivered_at,dead_lettered_at,cancelled_at), delivery_id
			LIMIT $3
			FOR UPDATE SKIP LOCKED
		)
		DELETE FROM webhook_deliveries d
		USING expired e
		WHERE d.tenant_id=$1::uuid AND d.delivery_id=e.delivery_id
	`, tenantID, retentionDays, limit)
	if err != nil {
		return 0, err
	}
	if err := tx.Commit(ctx); err != nil {
		return 0, err
	}
	return tag.RowsAffected(), nil
}

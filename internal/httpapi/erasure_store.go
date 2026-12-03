package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// RequestErasure atomically revokes any in-flight ingestion work, marks the
// asset for the existing retention reconciler, and creates one durable erasure.
func (s *PostgresStore) RequestErasure(ctx context.Context, tenantID, sessionID, erasureID, idempotencyKey string) (map[string]any, bool, error) {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, false, err
	}
	defer tx.Rollback(ctx)

	var raw []byte
	err = tx.QueryRow(ctx, `SELECT payload FROM ingestion_sessions
		WHERE tenant_id=$1::uuid AND session_id=$2::uuid FOR UPDATE`, tenantID, sessionID).Scan(&raw)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, false, ErrNotFound
	}
	if err != nil {
		return nil, false, err
	}
	session, err := decodePayload(raw)
	if err != nil {
		return nil, false, err
	}
	assetID, _ := session["asset_id"].(string)
	if assetID != "" && !isUUID(assetID) {
		return nil, false, ErrConflict
	}

	var existingID, existingSession, existingState string
	var requestedAt string
	var completedAt *string
	var attempts int
	err = tx.QueryRow(ctx, `SELECT erasure_id::text, session_id::text, state,
		requested_at::text, completed_at::text, attempts
		FROM ingestion_erasures WHERE tenant_id=$1::uuid AND session_id=$2::uuid`,
		tenantID, sessionID).Scan(&existingID, &existingSession, &existingState, &requestedAt, &completedAt, &attempts)
	if err == nil {
		if err := tx.Commit(ctx); err != nil {
			return nil, false, err
		}
		return erasureResponse(existingID, existingSession, existingState, &requestedAt, completedAt, attempts, ""), false, nil
	}
	if !errors.Is(err, pgx.ErrNoRows) {
		return nil, false, err
	}

	var conflictingSession string
	err = tx.QueryRow(ctx, `SELECT session_id::text FROM ingestion_erasures
		WHERE tenant_id=$1::uuid AND idempotency_key=$2`, tenantID, idempotencyKey).Scan(&conflictingSession)
	if err == nil {
		if conflictingSession != sessionID {
			return nil, false, ErrConflict
		}
		return nil, false, ErrConflict
	}
	if !errors.Is(err, pgx.ErrNoRows) {
		return nil, false, err
	}

	state, _ := session["state"].(string)
	session["erasure_id"] = erasureID
	session["erasure_requested_at"] = time.Now().UTC().Format(time.RFC3339Nano)
	session["updated_at"] = session["erasure_requested_at"]
	if state != "completed" && state != "failed" && state != "cancelled" && state != "expired" {
		session["state"] = "cancelled"
		delete(session, "lease")
		_, err = tx.Exec(ctx, `UPDATE ingestion_jobs SET state='cancelled', lease_owner=NULL,
			lease_expires_at=NULL, updated_at=now()
			WHERE tenant_id=$1::uuid AND session_id=$2::uuid AND state IN ('pending','leased')`, tenantID, sessionID)
		if err != nil {
			return nil, false, err
		}
	}
	payload, marshalErr := json.Marshal(session)
	if marshalErr != nil {
		return nil, false, marshalErr
	}
	_, err = tx.Exec(ctx, `UPDATE ingestion_sessions SET state=$1, payload=$2::jsonb, updated_at=now()
		WHERE tenant_id=$3::uuid AND session_id=$4::uuid`, session["state"], payload, tenantID, sessionID)
	if err != nil {
		return nil, false, err
	}
	_, err = tx.Exec(ctx, `DELETE FROM ingestion_upload_leases
		WHERE tenant_id=$1::uuid AND session_id=$2::uuid`, tenantID, sessionID)
	if err != nil {
		return nil, false, err
	}
	// The retention worker may race this request. Both paths use idempotent
	// object deletion; the erasure ledger is the authoritative completion state.
	if assetID != "" {
		_, err = tx.Exec(ctx, `UPDATE audio_assets SET
			payload=jsonb_set(payload, '{retention_expires_at}', to_jsonb(now()::text), true),
			updated_at=now()
			WHERE tenant_id=$1::uuid AND asset_id=$2::uuid`, tenantID, assetID)
		if err != nil {
			return nil, false, err
		}
	}
	_, err = tx.Exec(ctx, `INSERT INTO ingestion_erasures
		(erasure_id, tenant_id, session_id, asset_id, idempotency_key, state, requested_at, updated_at, available_at)
		VALUES ($1::uuid,$2::uuid,$3::uuid,nullif($4,'')::uuid,$5,'accepted',now(),now(),now())`,
		erasureID, tenantID, sessionID, assetID, idempotencyKey)
	if err != nil {
		return nil, false, err
	}
	if err := insertAuditEvent(ctx, tx, tenantID, sessionID, assetID, "asset.erasure_requested", "accepted", "", nil); err != nil {
		return nil, false, err
	}
	var requested string
	if err := tx.QueryRow(ctx, "SELECT requested_at::text FROM ingestion_erasures WHERE tenant_id=$1::uuid AND erasure_id=$2::uuid", tenantID, erasureID).Scan(&requested); err != nil {
		return nil, false, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, false, err
	}
	return erasureResponse(erasureID, sessionID, "accepted", &requested, nil, 0, ""), true, nil
}

func (s *PostgresStore) GetErasure(ctx context.Context, tenantID, erasureID string) (map[string]any, error) {
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	var id, sessionID, state string
	var requestedAt string
	var completedAt *string
	var lastError *string
	var attempts int
	err = tx.QueryRow(ctx, `SELECT erasure_id::text, session_id::text, state,
		requested_at::text, completed_at::text, last_error_code, attempts
		FROM ingestion_erasures WHERE tenant_id=$1::uuid AND erasure_id=$2::uuid`,
		tenantID, erasureID).Scan(&id, &sessionID, &state, &requestedAt, &completedAt, &lastError, &attempts)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	errorCode := ""
	if lastError != nil {
		errorCode = *lastError
	}
	return erasureResponse(id, sessionID, state, &requestedAt, completedAt, attempts, errorCode), nil
}

func erasureResponse(id, sessionID, state string, requestedAt, completedAt *string, attempts int, errorCode string) map[string]any {
	publicState := state
	if state == "accepted" || state == "processing" {
		publicState = "pending"
	}
	result := map[string]any{
		"erasure_id": id,
		"session_id": sessionID,
		"state": publicState,
		"attempts": attempts,
	}
	if requestedAt != nil {
		result["requested_at"] = *requestedAt
	}
	if completedAt != nil {
		result["completed_at"] = *completedAt
	} else {
		result["completed_at"] = nil
	}
	if errorCode != "" {
		result["error_code"] = errorCode
	}
	return result
}

package httpapi

import (
	"context"
	"strings"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

// RequestErasure atomically revokes any in-flight ingestion work, marks the
// asset for the existing retention reconciler, and creates one durable erasure.
func (s *PostgresStore) RequestErasure(ctx context.Context, tenantID, sessionID, erasureID, idempotencyKey string) (map[string]any, bool, error) {
	if !isUUID(tenantID) || !isUUID(sessionID) {
		return nil, false, ErrNotFound
	}
	tenantID = strings.ToLower(tenantID)
	sessionID = strings.ToLower(sessionID)

	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, false, err
	}
	defer tx.Rollback(ctx)

	// Match the retention worker's tenant/session/asset lock hierarchy. The
	// discovery read is deliberately unlocked; destructive advisory locks are
	// acquired before row locks, then the session is re-read under FOR UPDATE.
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock_shared(hashtextextended($1, 0))", tenantID+":tenant"); err != nil {
		return nil, false, err
	}
	var raw []byte
	err = tx.QueryRow(ctx, `SELECT payload FROM ingestion_sessions
		WHERE tenant_id=$1::uuid AND session_id=$2::uuid`, tenantID, sessionID).Scan(&raw)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, false, ErrNotFound
	}
	if err != nil {
		return nil, false, err
	}
	discoveredSession, err := decodePayload(raw)
	if err != nil {
		return nil, false, err
	}
	assetID, _ := discoveredSession["asset_id"].(string)
	if assetID != "" && !isUUID(assetID) {
		return nil, false, ErrConflict
	}
	assetID = strings.ToLower(assetID)

	for _, lockKey := range []string{
		tenantID + ":session:" + sessionID,
	} {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", lockKey); err != nil {
			return nil, false, err
		}
	}
	if assetID != "" {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", tenantID+":asset:"+assetID); err != nil {
			return nil, false, err
		}
	}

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
	lockedAssetID, _ := session["asset_id"].(string)
	lockedAssetID = strings.ToLower(lockedAssetID)
	if lockedAssetID != assetID {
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
		result, err := s.GetErasure(ctx, tenantID, existingID)
		return result, false, err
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
	// The same advisory lock order is used by evidence reads and retention.
	// Erasure state becomes authoritative before the worker performs object deletion.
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
	if err := tx.Commit(ctx); err != nil {
		return nil, false, err
	}
	result, err := s.GetErasure(ctx, tenantID, erasureID)
	return result, true, err
}

func (s *PostgresStore) GetErasure(ctx context.Context, tenantID, erasureID string) (map[string]any, error) {
    tx, err := s.beginTenant(ctx, tenantID)
    if err != nil {
        return nil, err
    }
    defer tx.Rollback(ctx)
    var id, sessionID, state string
    var requestedAt time.Time
    var completedAt *time.Time
    var lastError, assetID *string
    var attempts int
    err = tx.QueryRow(ctx, `SELECT erasure_id::text, session_id::text, state,
        requested_at, completed_at, last_error_code, attempts, asset_id::text
        FROM ingestion_erasures WHERE tenant_id=$1::uuid AND erasure_id=$2::uuid`,
        tenantID, erasureID).Scan(&id, &sessionID, &state, &requestedAt, &completedAt, &lastError, &attempts, &assetID)
    if errors.Is(err, pgx.ErrNoRows) {
        return nil, ErrNotFound
    }
    if err != nil {
        return nil, err
    }

    providerRetention := []map[string]any{}
    providerState := "not_required"
    if assetID != nil && *assetID != "" {
        rows, queryErr := tx.Query(ctx, `SELECT provider, provider_request_id, data_category,
            status, reason_code, evidence_source, review_after::text, expires_at::text
            FROM ingestion_provider_retention_events
            WHERE tenant_id=$1::uuid AND asset_id=$2::uuid
            ORDER BY created_at ASC, event_id ASC`, tenantID, *assetID)
        if queryErr != nil {
            return nil, queryErr
        }
        for rows.Next() {
            var provider, category, status, reason, evidence string
            var requestReference, reviewAfter, expiresAt *string
            if scanErr := rows.Scan(&provider, &requestReference, &category, &status, &reason, &evidence, &reviewAfter, &expiresAt); scanErr != nil {
                rows.Close()
                return nil, scanErr
            }
            var requestReferenceValue, reviewAfterValue, expiresAtValue any
            if requestReference != nil {
                requestReferenceValue = *requestReference
            }
            if reviewAfter != nil {
                reviewAfterValue = *reviewAfter
            }
            if expiresAt != nil {
                expiresAtValue = *expiresAt
            }
            item := map[string]any{
                "provider": provider,
                "data_category": category,
                "status": status,
                "reason_code": reason,
                "evidence_source": evidence,
                "request_reference": requestReferenceValue,
                "review_after": reviewAfterValue,
                "expires_at": expiresAtValue,
            }
            providerRetention = append(providerRetention, item)
        }
        if rowsErr := rows.Err(); rowsErr != nil {
            rows.Close()
            return nil, rowsErr
        }
        rows.Close()
        if len(providerRetention) == 0 {
            providerState = "unknown"
        } else {
            providerState = aggregateProviderRetentionState(providerRetention)
        }
    }
    legalHold, holdErr := s.applicableLegalHoldStatus(ctx, tx, tenantID, sessionID, assetID)
    if holdErr != nil {
        return nil, holdErr
    }
    providerLegalHold, providerHoldErr := s.applicableProviderLegalHoldStatus(ctx, tx, tenantID, sessionID, assetID)
    if providerHoldErr != nil {
        return nil, providerHoldErr
    }
    if err := tx.Commit(ctx); err != nil {
        return nil, err
    }
    errorCode := ""
    if lastError != nil {
        errorCode = *lastError
    }
    return erasureResponse(id, sessionID, state, formatErasureTimestamp(&requestedAt), formatErasureTimestamp(completedAt), attempts, errorCode, providerRetention, providerState, legalHold, providerLegalHold), nil
}

// formatErasureTimestamp emits RFC3339 timestamps required by the public
// Consumer API date-time schema. PostgreSQL's default ::text representation
// is not RFC3339 and cannot be decoded by strict API clients.
func formatErasureTimestamp(value *time.Time) *string {
    if value == nil {
        return nil
    }
    formatted := value.UTC().Format(time.RFC3339Nano)
    return &formatted
}

func aggregateProviderRetentionState(events []map[string]any) string {
    if len(events) == 0 {
        return "unknown"
    }
    latestByKey := make(map[string]map[string]any, len(events))
    for _, event := range events {
        provider, _ := event["provider"].(string)
        category, _ := event["data_category"].(string)
        requestReference := ""
        switch value := event["request_reference"].(type) {
        case string:
            requestReference = value
        case *string:
            if value != nil {
                requestReference = *value
            }
        }
        key := provider + "\x00" + requestReference + "\x00" + category
        latestByKey[key] = event
    }

    sawFailed := false
    sawPending := false
    sawRetryable := false
    sawUnsupported := false
    sawRetained := false
    sawOptOut := false
    sawVerifiedDeleted := false
    for _, event := range latestByKey {
        status, _ := event["status"].(string)
        switch status {
        case "failed":
            sawFailed = true
        case "accepted", "pending":
            sawPending = true
        case "retryable":
            sawRetryable = true
        case "unsupported":
            sawUnsupported = true
        case "retained_by_policy":
            sawRetained = true
        case "policy_opt_out_requested":
            sawOptOut = true
        case "verified_deleted":
            sawVerifiedDeleted = true
        case "not_required":
        default:
            return "unknown"
        }
    }
    // Use deterministic precedence: an active/pending operation dominates
    // retryable work; any failure prevents a successful aggregate.
    switch {
    case sawFailed:
        return "failed"
    case sawPending:
        return "pending"
    case sawRetryable:
        return "retryable"
    case sawUnsupported:
        return "unsupported"
    case sawRetained:
        return "retained_by_policy"
    case sawOptOut:
        return "policy_opt_out_requested"
    case sawVerifiedDeleted:
        return "verified_deleted"
    default:
        return "not_required"
    }
}

func erasureResponse(id, sessionID, state string, requestedAt, completedAt *string, attempts int, errorCode string, providerRetention []map[string]any, providerState string, legalHolds ...map[string]any) map[string]any {
    legalHold := map[string]any{
        "state": "unknown",
        "reason_code": "LEGAL_HOLD_REGISTRY_UNAVAILABLE",
        "evidence_source": "registry_unavailable",
    }
    if len(legalHolds) > 0 && legalHolds[0] != nil {
        legalHold = legalHolds[0]
    }
    providerLegalHold := map[string]any{
        "state": "unknown",
        "reason_code": "PROVIDER_HOLD_REGISTRY_UNAVAILABLE",
        "evidence_source": "registry_unavailable",
    }
    if len(legalHolds) > 1 && legalHolds[1] != nil {
        providerLegalHold = legalHolds[1]
    }
    combinedLegalHold := make(map[string]any, len(legalHold)+3)
    for key, value := range legalHold {
        combinedLegalHold[key] = value
    }
    combinedLegalHold["provider_state"] = providerLegalHold["state"]
    combinedLegalHold["provider_reason_code"] = providerLegalHold["reason_code"]
    combinedLegalHold["provider_evidence_source"] = providerLegalHold["evidence_source"]
    legalHold = combinedLegalHold
    publicState := state
    if state == "processing" {
        publicState = "in_progress"
    }
    endToEndState := "pending"
    if publicState == "failed" || providerState == "failed" {
        endToEndState = "failed"
    } else if legalHold["state"] == "active" || legalHold["provider_state"] == "active" {
        endToEndState = "retention_exception"
    } else if publicState == "completed" {
        if providerState == "pending" {
            endToEndState = "pending"
        } else {
            // Provider metadata and backups are independently tracked.
            // Unknown or policy-retained copies prevent end-to-end completion.
            endToEndState = "retention_exception"
        }
    }
    result := map[string]any{
        "erasure_id": id,
        "session_id": sessionID,
        "state": publicState,
        "local_state": publicState,
        "end_to_end_state": endToEndState,
        "provider_state": providerState,
        "provider_retention": providerRetention,
        "backup_retention": map[string]any{
            "state": "unknown",
            "reason_code": "NO_CONFIGURED_BACKUP_EXPIRY_POLICY",
            "evidence_source": "repository_inventory",
            "expires_at": nil,
        },
        "legal_hold": legalHold,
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

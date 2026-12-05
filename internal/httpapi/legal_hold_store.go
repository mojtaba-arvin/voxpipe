package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
)

type LegalHoldInput struct {
	ScopeType       string
	ScopeID         string
	DataCategories  []string
	ReasonReference string
	ReviewAfter     time.Time
	ExpiresAt       *time.Time
}

type LegalHoldRegistry interface {
	CreateLegalHold(context.Context, string, string, string, LegalHoldInput) (map[string]any, error)
	GetLegalHold(context.Context, string, string) (map[string]any, error)
	ReviewLegalHold(context.Context, string, string, string, time.Time) (map[string]any, error)
	ReleaseLegalHold(context.Context, string, string, string, string) (map[string]any, error)
}

func (s *PostgresStore) CreateLegalHold(ctx context.Context, tenantID, holdID, actorRef string, input LegalHoldInput) (map[string]any, error) {
	if !isUUID(tenantID) || !isUUID(holdID) || len(actorRef) != 64 {
		return nil, ErrConflict
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)

	// Serialize hold registration with the worker's destructive-boundary guard.
	// Workers acquire the same tenant key before session/asset keys and retain
	// session-level advisory locks while deleting objects and metadata.
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", tenantID+":tenant"); err != nil {
		return nil, err
	}
	if input.ScopeType == "session" || input.ScopeType == "asset" {
		lockKey := tenantID + ":" + input.ScopeType + ":" + input.ScopeID
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", lockKey); err != nil {
			return nil, err
		}
	}

	if input.ScopeType == "session" || input.ScopeType == "asset" {
		if !isUUID(input.ScopeID) {
			return nil, ErrConflict
		}
		var exists bool
		if input.ScopeType == "session" {
			err := tx.QueryRow(ctx, `
				SELECT EXISTS (
					SELECT 1 FROM ingestion_sessions s
					WHERE s.tenant_id=$1::uuid AND s.session_id=$2::uuid
					  AND (
						NOT ('audio_transcript_content' = ANY($3::text[]))
						OR NOT EXISTS (
							SELECT 1 FROM ingestion_erasures e
							WHERE e.tenant_id=s.tenant_id AND e.session_id=s.session_id AND e.state='completed'
						)
					  )
				)
			`, tenantID, input.ScopeID, input.DataCategories).Scan(&exists)
			if err != nil { return nil, err }
		} else {
			hasAudioCategory := false
			for _, category := range input.DataCategories {
				if category == "audio_transcript_content" {
					hasAudioCategory = true
					break
				}
			}
			targetTable := "ingestion_provider_retention_events"
			if hasAudioCategory {
				targetTable = "audio_assets"
			}
			query := "SELECT EXISTS (SELECT 1 FROM " + targetTable + " WHERE tenant_id=$1::uuid AND asset_id=$2::uuid)"
			if err := tx.QueryRow(ctx, query, tenantID, input.ScopeID).Scan(&exists); err != nil {
				return nil, err
			}
		}
		if !exists {
			return nil, ErrNotFound
		}
	} else if input.ScopeType != "tenant" || input.ScopeID != "" {
		return nil, ErrConflict
	}

	var expiresAt *string
	if input.ExpiresAt != nil {
		value := input.ExpiresAt.UTC().Format(time.RFC3339Nano)
		expiresAt = &value
	}
	registeredAt := time.Now().UTC()
	var result map[string]any
	row := tx.QueryRow(ctx, `
		INSERT INTO legal_holds
			(hold_id, tenant_id, scope_type, scope_id, data_categories, reason_reference,
			 owner_actor_ref, registered_at, review_after, expires_at)
		VALUES ($1::uuid, $2::uuid, $3, nullif($4,'')::uuid, $5, $6, $7, $8, $9, nullif($10,'')::timestamptz)
		RETURNING hold_id::text, scope_type, scope_id::text, data_categories, status,
			registered_at, review_after, expires_at,
			reviewed_at, released_at
	`, holdID, tenantID, input.ScopeType, input.ScopeID, input.DataCategories,
		input.ReasonReference, actorRef, registeredAt, input.ReviewAfter, expiresAt)
	result, err = scanLegalHold(row)
	if err != nil {
		return nil, err
	}
	if err := insertLegalHoldEvent(ctx, tx, tenantID, holdID, "registered", actorRef,
		map[string]any{"scope_type": input.ScopeType, "category_count": len(input.DataCategories), "review_after": input.ReviewAfter.UTC().Format(time.RFC3339Nano)}); err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func (s *PostgresStore) GetLegalHold(ctx context.Context, tenantID, holdID string) (map[string]any, error) {
	if !isUUID(tenantID) || !isUUID(holdID) {
		return nil, ErrNotFound
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	row := tx.QueryRow(ctx, `
		SELECT hold_id::text, scope_type, scope_id::text, data_categories, status,
			registered_at, review_after, expires_at::text,
			reviewed_at, released_at
		FROM legal_holds WHERE tenant_id=$1::uuid AND hold_id=$2::uuid
	`, tenantID, holdID)
	result, err := scanLegalHold(row)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func (s *PostgresStore) ReviewLegalHold(ctx context.Context, tenantID, holdID, actorRef string, reviewAfter time.Time) (map[string]any, error) {
	if !isUUID(tenantID) || !isUUID(holdID) || len(actorRef) != 64 {
		return nil, ErrConflict
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	row := tx.QueryRow(ctx, `
		UPDATE legal_holds
		SET review_after=$4, reviewed_at=now(), reviewed_by_actor_ref=$3
		WHERE tenant_id=$1::uuid AND hold_id=$2::uuid AND status='active'
			AND (expires_at IS NULL OR expires_at > now())
			AND (expires_at IS NULL OR $4 <= expires_at)
		RETURNING hold_id::text, scope_type, scope_id::text, data_categories, status,
			registered_at, review_after, expires_at::text,
			reviewed_at, released_at
	`, tenantID, holdID, actorRef, reviewAfter)
	result, err := scanLegalHold(row)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrConflict
	}
	if err != nil {
		return nil, err
	}
	if err := insertLegalHoldEvent(ctx, tx, tenantID, holdID, "reviewed", actorRef,
		map[string]any{"review_after": reviewAfter.UTC().Format(time.RFC3339Nano)}); err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func (s *PostgresStore) ReleaseLegalHold(ctx context.Context, tenantID, holdID, actorRef, reasonCode string) (map[string]any, error) {
	if !isUUID(tenantID) || !isUUID(holdID) || len(actorRef) != 64 {
		return nil, ErrConflict
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)
	row := tx.QueryRow(ctx, `
		UPDATE legal_holds
		SET status='released', released_at=now(), released_by_actor_ref=$3, release_reason_code=$4
		WHERE tenant_id=$1::uuid AND hold_id=$2::uuid AND status='active'
		RETURNING hold_id::text, scope_type, scope_id::text, data_categories, status,
			registered_at, review_after, expires_at::text,
			reviewed_at, released_at
	`, tenantID, holdID, actorRef, reasonCode)
	result, err := scanLegalHold(row)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrConflict
	}
	if err != nil {
		return nil, err
	}
	if err := insertLegalHoldEvent(ctx, tx, tenantID, holdID, "released", actorRef,
		map[string]any{"release_reason_code": reasonCode}); err != nil {
		return nil, err
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func scanLegalHold(row pgx.Row) (map[string]any, error) {
	var id, scopeType, status string
	var registeredAt, reviewAfter time.Time
	var scopeID *string
	var expiresAt, reviewedAt, releasedAt *time.Time
	var categories []string
	if err := row.Scan(&id, &scopeType, &scopeID, &categories, &status,
		&registeredAt, &reviewAfter, &expiresAt, &reviewedAt, &releasedAt); err != nil {
		return nil, err
	}
	state := status
	if status == "active" && expiresAt != nil && !expiresAt.After(time.Now().UTC()) {
		state = "expired"
	}
	var scopeValue, expiryValue, reviewedValue, releasedValue any
	if scopeID != nil { scopeValue = *scopeID }
	if expiresAt != nil { expiryValue = expiresAt.UTC().Format(time.RFC3339Nano) }
	if reviewedAt != nil { reviewedValue = reviewedAt.UTC().Format(time.RFC3339Nano) }
	if releasedAt != nil { releasedValue = releasedAt.UTC().Format(time.RFC3339Nano) }
	return map[string]any{
		"hold_id": id, "scope_type": scopeType, "scope_id": scopeValue,
		"data_categories": categories, "state": state,
		"registered_at": registeredAt.UTC().Format(time.RFC3339Nano),
		"review_after": reviewAfter.UTC().Format(time.RFC3339Nano),
		"expires_at": expiryValue, "reviewed_at": reviewedValue, "released_at": releasedValue,
	}, nil
}

func insertLegalHoldEvent(ctx context.Context, tx pgx.Tx, tenantID, holdID, eventType, actorRef string, metadata map[string]any) error {
	eventID, err := newUUID()
	if err != nil { return err }
	payload, err := json.Marshal(metadata)
	if err != nil { return err }
	_, err = tx.Exec(ctx, `
		INSERT INTO legal_hold_events (event_id, tenant_id, hold_id, event_type, actor_ref, metadata)
		VALUES ($1::uuid, $2::uuid, $3::uuid, $4, $5, $6::jsonb)
	`, eventID, tenantID, holdID, eventType, actorRef, payload)
	return err
}

func (s *PostgresStore) applicableProviderLegalHoldStatus(ctx context.Context, tx pgx.Tx, tenantID, sessionID string, assetID *string) (map[string]any, error) {
	var asset string
	if assetID != nil { asset = *assetID }
	var state string
	err := tx.QueryRow(ctx, `
		SELECT CASE
			WHEN bool_or(status='active' AND (expires_at IS NULL OR expires_at > now())) THEN 'active'
			WHEN bool_or(status='active' AND expires_at <= now()) THEN 'expired'
			WHEN bool_or(status='released') THEN 'released'
			ELSE 'not_required'
		END
		FROM legal_holds
		WHERE tenant_id=$1::uuid
		  AND data_categories && ARRAY['request_metadata','summarized_usage','external_provider_data','all_provider_data']::text[]
		  AND (
			scope_type='tenant'
			OR (scope_type='session' AND scope_id=$2::uuid)
			OR (scope_type='asset' AND scope_id=nullif($3,'')::uuid)
		)
	`, tenantID, sessionID, asset).Scan(&state)
	if err != nil { return nil, err }
	reason := "NO_APPLICABLE_PROVIDER_HOLD"
	if state == "active" { reason = "ACTIVE_PROVIDER_DATA_HOLD" }
	if state == "released" { reason = "PROVIDER_HOLD_RELEASED" }
	if state == "expired" { reason = "PROVIDER_HOLD_EXPIRED" }
	return map[string]any{"state": state, "reason_code": reason, "evidence_source": "legal_hold_registry"}, nil
}

func (s *PostgresStore) applicableLegalHoldStatus(ctx context.Context, tx pgx.Tx, tenantID, sessionID string, assetID *string) (map[string]any, error) {
	var asset string
	if assetID != nil { asset = *assetID }
	var state string
	err := tx.QueryRow(ctx, `
		SELECT CASE
			WHEN bool_or(status='active' AND (expires_at IS NULL OR expires_at > now())) THEN 'active'
			WHEN bool_or(status='active' AND expires_at <= now()) THEN 'expired'
			WHEN bool_or(status='released') THEN 'released'
			ELSE 'not_required'
		END
		FROM legal_holds
		WHERE tenant_id=$1::uuid
		  AND 'audio_transcript_content' = ANY(data_categories)
		  AND (
			scope_type='tenant'
			OR (scope_type='session' AND scope_id=$2::uuid)
			OR (scope_type='asset' AND scope_id=nullif($3,'')::uuid)
		)
	`, tenantID, sessionID, asset).Scan(&state)
	if err != nil { return nil, err }
	reason := "NO_APPLICABLE_LEGAL_HOLD"
	if state == "active" { reason = "ACTIVE_LEGAL_HOLD" }
	if state == "released" { reason = "LEGAL_HOLD_RELEASED" }
	if state == "expired" { reason = "LEGAL_HOLD_EXPIRED" }
	return map[string]any{"state": state, "reason_code": reason, "evidence_source": "legal_hold_registry"}, nil
}

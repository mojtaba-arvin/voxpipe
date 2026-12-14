package httpapi

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"
)

// GetWorkflowStatusByAsset returns only the durable workflow state and a bounded
// machine error code. It intentionally does not expose workflow or step IDs.
func (s *PostgresStore) GetWorkflowStatusByAsset(
	ctx context.Context, tenantID, assetID string,
) (string, string, error) {
	if !isUUID(assetID) {
		return "", "", ErrNotFound
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return "", "", err
	}
	defer tx.Rollback(ctx)

	var state, errorCode string
	err = tx.QueryRow(ctx, `
		SELECT w.state,
		       COALESCE((
		           SELECT step.last_error_code
		           FROM workflow_steps AS step
		           WHERE step.tenant_id = w.tenant_id
		             AND step.workflow_id = w.workflow_id
		             AND step.state = 'failed'
		           ORDER BY step.ordinal DESC
		           LIMIT 1
		       ), '')
		FROM workflow_runs AS w
		WHERE w.tenant_id = $1 AND w.asset_id = $2::uuid
		ORDER BY w.created_at DESC, w.workflow_id DESC
		LIMIT 1
	`, tenantID, assetID).Scan(&state, &errorCode)
	if errors.Is(err, pgx.ErrNoRows) {
		return "", "", ErrNotFound
	}
	if err != nil {
		return "", "", err
	}
	if err = tx.Commit(ctx); err != nil {
		return "", "", err
	}
	return state, errorCode, nil
}

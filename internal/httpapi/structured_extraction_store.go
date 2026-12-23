package httpapi

import (
    "context"
    "crypto/sha1"
    "encoding/hex"
    "encoding/json"
    "errors"
    "fmt"
    "strings"

    "github.com/jackc/pgx/v5"
)

type StructuredExtractionStore interface {
    CreateStructuredExtraction(context.Context, string, string, int) (map[string]any, error)
    GetStructuredExtraction(context.Context, string, string) (map[string]any, error)
}

func uuid5URL(name string) string {
    namespace, _ := hex.DecodeString("6ba7b8119dad11d180b400c04fd430c8")
    input := append(namespace, []byte(name)...)
    sum := sha1.Sum(input)
    value := sum[:16]
    value[6] = (value[6] & 0x0f) | 0x50
    value[8] = (value[8] & 0x3f) | 0x80
    encoded := hex.EncodeToString(value)
    return encoded[:8] + "-" + encoded[8:12] + "-" + encoded[12:16] + "-" + encoded[16:20] + "-" + encoded[20:]
}

// CreateStructuredExtraction enqueues one immutable transcript revision. The
// workflow journal contains only UUIDs, revision and idempotency metadata.
func (s *PostgresStore) CreateStructuredExtraction(
    ctx context.Context, tenantID, transcriptID string, revision int,
) (map[string]any, error) {
    if !isUUID(tenantID) || !isUUID(transcriptID) || revision < 1 {
        return nil, fmt.Errorf("invalid structured extraction source")
    }
    tx, err := s.beginTenant(ctx, tenantID)
    if err != nil { return nil, err }
    defer tx.Rollback(ctx)

    var assetID, language string
    err = tx.QueryRow(ctx, `
        SELECT asset_id::text, language FROM transcripts
        WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3
    `, tenantID, transcriptID, revision).Scan(&assetID, &language)
    if errors.Is(err, pgx.ErrNoRows) { return nil, ErrNotFound }
    if err != nil { return nil, err }

    var segmentCount int
    if err = tx.QueryRow(ctx, `
        SELECT count(*) FROM transcript_segments
        WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3
    `, tenantID, transcriptID, revision).Scan(&segmentCount); err != nil { return nil, err }
    if segmentCount < 1 { return nil, ErrConflict }

    // One extraction request per transcript revision. A repeated request returns
    // the same workflow; changing the transcript requires a new immutable revision.
    idempotencyKey := "structured-extraction:" + transcriptID + ":" + fmt.Sprint(revision)
    workflowID := uuid5URL(tenantID + ":" + idempotencyKey)
    stepID := uuid5URL(workflowID + ":extract")
    refs, err := json.Marshal(map[string]any{
        "asset_id": assetID, "transcript_id": transcriptID, "revision": revision,
        "idempotency_key": idempotencyKey,
    })
    if err != nil { return nil, err }

    _, err = tx.Exec(ctx, `
        INSERT INTO workflow_runs
            (tenant_id, workflow_id, asset_id, workflow_type, workflow_version, idempotency_key, state)
        VALUES ($1::uuid,$2::uuid,$3::uuid,'structured.extract','v1',$4,'pending')
        ON CONFLICT (tenant_id,idempotency_key) DO NOTHING
    `, tenantID, workflowID, assetID, idempotencyKey)
    if err != nil { return nil, err }

    var actualWorkflowID, actualAssetID, workflowType, workflowVersion string
    err = tx.QueryRow(ctx, `
        SELECT workflow_id::text, asset_id::text, workflow_type, workflow_version
        FROM workflow_runs WHERE tenant_id=$1::uuid AND idempotency_key=$2
    `, tenantID, idempotencyKey).Scan(&actualWorkflowID, &actualAssetID, &workflowType, &workflowVersion)
    if err != nil { return nil, err }
    if actualWorkflowID != workflowID || actualAssetID != assetID || workflowType != "structured.extract" || workflowVersion != "v1" {
        return nil, ErrConflict
    }

    _, err = tx.Exec(ctx, `
        INSERT INTO workflow_steps
            (tenant_id, workflow_id, step_id, ordinal, step_name, state, input_refs, max_attempts)
        VALUES ($1::uuid,$2::uuid,$3::uuid,0,'structured.extract','pending',$4::jsonb,3)
        ON CONFLICT (tenant_id,workflow_id,ordinal) DO NOTHING
    `, tenantID, workflowID, stepID, refs)
    if err != nil { return nil, err }

    var actualStepName string
    var actualRefs []byte
    err = tx.QueryRow(ctx, `
        SELECT step_name,input_refs FROM workflow_steps
        WHERE tenant_id=$1::uuid AND workflow_id=$2::uuid AND ordinal=0
    `, tenantID, workflowID).Scan(&actualStepName, &actualRefs)
    if err != nil { return nil, err }
    var expectedRefs any
    var storedRefs any
    if err = json.Unmarshal(refs, &expectedRefs); err != nil { return nil, err }
    if err = json.Unmarshal(actualRefs, &storedRefs); err != nil { return nil, err }
    expectedJSON, _ := json.Marshal(expectedRefs)
    actualJSON, _ := json.Marshal(storedRefs)
    if actualStepName != "structured.extract" || string(expectedJSON) != string(actualJSON) {
        return nil, ErrConflict
    }
    if err = tx.Commit(ctx); err != nil { return nil, err }
    return map[string]any{
        "extraction_id": workflowID, "transcript_id": transcriptID,
        "revision": revision, "asset_id": assetID, "language": language,
        "state": "pending",
    }, nil
}

func (s *PostgresStore) GetStructuredExtraction(
    ctx context.Context, tenantID, extractionID string,
) (map[string]any, error) {
    if !isUUID(extractionID) { return nil, ErrNotFound }
    tx, err := s.beginTenant(ctx, tenantID)
    if err != nil { return nil, err }
    defer tx.Rollback(ctx)

    var state, errorCode, transcriptID string
    var revision int
    err = tx.QueryRow(ctx, `
        SELECT w.state,
               COALESCE((SELECT step.last_error_code FROM workflow_steps AS step
                   WHERE step.tenant_id=w.tenant_id AND step.workflow_id=w.workflow_id
                     AND step.state='failed' ORDER BY step.ordinal DESC LIMIT 1),''),
               step.input_refs->>'transcript_id',
               (step.input_refs->>'revision')::integer
        FROM workflow_runs AS w
        JOIN workflow_steps AS step
          ON step.tenant_id=w.tenant_id AND step.workflow_id=w.workflow_id
        WHERE w.tenant_id=$1::uuid AND w.workflow_id=$2::uuid
          AND w.workflow_type='structured.extract'
        ORDER BY step.ordinal LIMIT 1
    `, tenantID, extractionID).Scan(&state, &errorCode, &transcriptID, &revision)
    if errors.Is(err, pgx.ErrNoRows) { return nil, ErrNotFound }
    if err != nil { return nil, err }

    response := map[string]any{
        "extraction_id": extractionID, "transcript_id": transcriptID,
        "revision": revision, "state": state,
    }
    if errorCode != "" { response["error_code"] = strings.ToUpper(errorCode) }
    if state == "completed" {
        var result []byte
        err = tx.QueryRow(ctx, `
            SELECT result FROM structured_extractions
            WHERE tenant_id=$1::uuid AND extraction_id=$2::uuid
        `, tenantID, extractionID).Scan(&result)
        if errors.Is(err, pgx.ErrNoRows) {
            response["state"] = "failed"
            response["error_code"] = "EXTRACTION_RESULT_MISSING"
        } else if err != nil { return nil, err
        } else {
            var decoded any
            if err = json.Unmarshal(result, &decoded); err != nil { return nil, err }
            response["result"] = decoded
        }
    }
    if err = tx.Commit(ctx); err != nil { return nil, err }
    return response, nil
}

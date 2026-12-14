package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strconv"
)

const maxTranscriptResultResponseBytes = 1 << 20

type workflowStatusReader interface {
	GetWorkflowStatusByAsset(context.Context, string, string) (string, string, error)
}

func safeResultErrorCode(value, fallback string) string {
	if len(value) < 1 || len(value) > 64 {
		return fallback
	}
	for _, character := range value {
		if !((character >= 'A' && character <= 'Z') ||
			(character >= '0' && character <= '9') || character == '_') {
			return fallback
		}
	}
	return value
}

func (s *Server) getIngestionResult(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeTranscriptResultRead)
	if !ok {
		return
	}
	sessionID := r.PathValue("session_id")
	if !isUUID(sessionID) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Ingestion result was not found")
		return
	}

	query := r.URL.Query()
	allowed := map[string]bool{"limit": true, "offset": true, "transcript_id": true, "revision": true}
	for key, values := range query {
		if !allowed[key] || len(values) != 1 {
			writeError(w, http.StatusBadRequest, "INVALID_RESULT_QUERY", "Result query parameters are invalid")
			return
		}
	}
	limit, err := parseBoundedQueryInt(query, "limit", 100, 1, 100)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_RESULT_LIMIT", "limit must be between 1 and 100")
		return
	}
	offset, err := parseBoundedQueryInt(query, "offset", 0, 0, 10000)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_RESULT_OFFSET", "offset must be between 0 and 10000")
		return
	}
	var transcriptID *string
	var revision *int
	if values, exists := query["transcript_id"]; exists {
		value := values[0]
		if !isUUID(value) {
			writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_ID", "transcript_id must be a UUID")
			return
		}
		transcriptID = &value
	}
	if values, exists := query["revision"]; exists {
		value, parseErr := strconv.Atoi(values[0])
		if parseErr != nil || value < 1 {
			writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_REVISION", "revision must be a positive integer")
			return
		}
		revision = &value
	}
	if (transcriptID == nil) != (revision == nil) {
		writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_SELECTOR", "transcript_id and revision must be supplied together")
		return
	}

	session, job, err := s.store.GetStatus(r.Context(), principal.TenantID, sessionID)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	sessionState, _ := session["state"].(string)
	response := map[string]any{"session_id": sessionID}
	resultState := "failed"
	errorCode := ""
	assetID, _ := session["asset_id"].(string)

	switch sessionState {
	case "created", "receiving", "finalizing":
		resultState = "not_ready"
	case "queued", "processing":
		resultState = "pending"
	case "failed", "cancelled", "expired":
		resultState = "failed"
		if failure, ok := session["failure"].(map[string]any); ok {
			errorCode, _ = failure["code"].(string)
		}
		if errorCode == "" && job != nil {
			errorCode, _ = job["last_error_code"].(string)
		}
		errorCode = safeResultErrorCode(errorCode, "INGESTION_FAILED")
	case "completed":
		if !isUUID(assetID) {
			resultState = "pending"
			errorCode = "RESULT_SOURCE_NOT_READY"
			break
		}
		result, resultErr := s.store.GetTranscriptByAsset(
			r.Context(), principal.TenantID, assetID, transcriptID, revision, limit, offset,
		)
		if errors.Is(resultErr, ErrNotFound) {
			resultState = "pending"
			errorCode = "TRANSCRIPT_NOT_READY"
			if workflowReader, supported := s.store.(workflowStatusReader); supported {
				workflowState, workflowErrorCode, workflowErr := workflowReader.GetWorkflowStatusByAsset(
					r.Context(), principal.TenantID, assetID,
				)
				if workflowErr != nil && !errors.Is(workflowErr, ErrNotFound) {
					writeStoreError(w, workflowErr)
					return
				}
				if workflowErr == nil {
					switch workflowState {
					case "pending", "running", "waiting_approval":
						resultState = "pending"
						errorCode = "TRANSCRIPT_NOT_READY"
					case "failed":
						resultState = "failed"
						errorCode = safeResultErrorCode(workflowErrorCode, "TRANSCRIPTION_FAILED")
					case "cancelled":
						resultState = "failed"
						errorCode = "WORKFLOW_CANCELLED"
					case "completed":
						resultState = "failed"
						errorCode = "TRANSCRIPT_NOT_PERSISTED"
					default:
						resultState = "failed"
						errorCode = "WORKFLOW_STATE_INVALID"
					}
				}
			}
			break
		}
		if resultErr != nil {
			writeStoreError(w, resultErr)
			return
		}
		resultState = "completed"
		response["result"] = result
	default:
		resultState = "failed"
		errorCode = "INGESTION_STATE_INVALID"
	}

	response["state"] = resultState
	if errorCode != "" {
		response["error_code"] = errorCode
	}
	encoded, err := json.Marshal(response)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "The result could not be encoded")
		return
	}
	if len(encoded) > maxTranscriptResultResponseBytes {
		rejectedMetadata := map[string]any{"limit": limit, "offset": offset}
		if principal.ActorRef != "" {
			rejectedMetadata["actor_ref"] = principal.ActorRef
		}
		if auditErr := s.store.RecordAuditEvent(r.Context(), principal.TenantID, sessionID, assetID,
			"transcript.result.read", "rejected", "RESULT_TOO_LARGE", rejectedMetadata); auditErr != nil {
			writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "The result request could not be audited")
			return
		}
		writeError(w, http.StatusRequestEntityTooLarge, "RESULT_TOO_LARGE", "The transcript result page exceeds the response limit")
		return
	}
	metadata := map[string]any{"result_state": resultState, "limit": limit, "offset": offset}
	if principal.ActorRef != "" {
		metadata["actor_ref"] = principal.ActorRef
	}
	if revision != nil {
		metadata["revision"] = *revision
	}
	if auditErr := s.store.RecordAuditEvent(r.Context(), principal.TenantID, sessionID, assetID,
		"transcript.result.read", resultState, errorCode, metadata); auditErr != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "The result request could not be audited")
		return
	}
	writeJSON(w, http.StatusOK, response)
}


package httpapi

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"strings"
)

func structuredExtractionConfigured() bool {
	return strings.TrimSpace(os.Getenv("VOXPIPE_STRUCTURED_LLM_ENDPOINT")) != "" &&
		strings.TrimSpace(os.Getenv("VOXPIPE_STRUCTURED_LLM_MODEL")) != "" &&
		strings.TrimSpace(os.Getenv("VOXPIPE_STRUCTURED_LLM_MODEL_VERSION")) != ""
}

const maxStructuredExtractionResponseBytes = 1 << 20

func assetIDFromStructuredResult(result map[string]any) string {
	assetID, _ := result["asset_id"].(string)
	return assetID
}

type createStructuredExtractionRequest struct {
	Revision int `json:"revision"`
}

// POST /v1/transcripts/{transcript_id}/extractions.
// Requests are idempotent for a tenant and immutable transcript revision.
func (s *Server) createStructuredExtraction(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeTranscriptExtract)
	if !ok {
		return
	}
	transcriptID := r.PathValue("transcript_id")
	if !isUUID(transcriptID) {
		writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_ID", "transcript_id must be a UUID")
		return
	}
	var request createStructuredExtractionRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4096))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_EXTRACTION_REQUEST", "request must contain a positive transcript revision")
		return
	}
	var extra any
	if err := decoder.Decode(&extra); err != io.EOF {
		writeError(w, http.StatusBadRequest, "INVALID_EXTRACTION_REQUEST", "request must contain exactly one JSON object")
		return
	}
	if request.Revision < 1 {
		writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_REVISION", "revision must be a positive integer")
		return
	}
	if !structuredExtractionConfigured() {
		writeError(w, http.StatusServiceUnavailable, "STRUCTURED_EXTRACTION_NOT_CONFIGURED", "configure an explicit structured extraction provider before requesting extraction")
		return
	}
	store, supported := s.store.(StructuredExtractionStore)
	if !supported {
		writeError(w, http.StatusServiceUnavailable, "STRUCTURED_EXTRACTION_UNAVAILABLE", "structured extraction is not enabled by this API store")
		return
	}
	result, err := store.CreateStructuredExtraction(r.Context(), principal.TenantID, transcriptID, request.Revision)
	if err != nil {
		if errors.Is(err, ErrNotFound) {
			writeError(w, http.StatusNotFound, "TRANSCRIPT_NOT_FOUND", "the requested transcript revision was not found in this tenant")
			return
		}
		if errors.Is(err, ErrConflict) {
			writeError(w, http.StatusConflict, "EXTRACTION_SOURCE_NOT_READY", "the transcript revision has no extractable segments or conflicts with an existing request")
			return
		}
		writeStoreError(w, err)
		return
	}
	assetID, _ := result["asset_id"].(string)
	metadata := map[string]any{"revision": request.Revision}
	if principal.ActorRef != "" {
		metadata["actor_ref"] = principal.ActorRef
	}
	if auditErr := s.store.RecordAuditEvent(
		r.Context(), principal.TenantID, "", assetID,
		"structured_extraction.request", "accepted", "", metadata,
	); auditErr != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "the extraction request could not be audited")
		return
	}
	writeJSON(w, http.StatusAccepted, result)
}

// GET /v1/extractions/{extraction_id}.
func (s *Server) getStructuredExtraction(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeStructuredRead)
	if !ok {
		return
	}
	extractionID := r.PathValue("extraction_id")
	if !isUUID(extractionID) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "structured extraction was not found")
		return
	}
	store, supported := s.store.(StructuredExtractionStore)
	if !supported {
		writeError(w, http.StatusServiceUnavailable, "STRUCTURED_EXTRACTION_UNAVAILABLE", "structured extraction is not enabled by this API store")
		return
	}
	result, err := store.GetStructuredExtraction(r.Context(), principal.TenantID, extractionID)
	if errors.Is(err, ErrNotFound) {
		writeError(w, http.StatusNotFound, "EXTRACTION_NOT_FOUND", "structured extraction was not found in this tenant")
		return
	}
	if err != nil {
		writeStoreError(w, err)
		return
	}
	attachStructuredEvidenceReferences(result)
	encoded, err := json.Marshal(result)
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "the extraction result could not be encoded")
		return
	}
	if len(encoded) > maxStructuredExtractionResponseBytes {
		writeError(w, http.StatusRequestEntityTooLarge, "RESULT_TOO_LARGE", "the structured extraction result exceeds the response limit")
		return
	}
	state, _ := result["state"].(string)
	errorCode, _ := result["error_code"].(string)
	metadata := map[string]any{"result_state": state}
	if revision, ok := result["revision"].(int); ok {
		metadata["revision"] = revision
	}
	if principal.ActorRef != "" {
		metadata["actor_ref"] = principal.ActorRef
	}
	if auditErr := s.store.RecordAuditEvent(
		r.Context(), principal.TenantID, "", assetIDFromStructuredResult(result),
		"structured_extraction.read", state, safeResultErrorCode(errorCode, ""), metadata,
	); auditErr != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "the extraction result could not be audited")
		return
	}
	writeJSON(w, http.StatusOK, result)
}

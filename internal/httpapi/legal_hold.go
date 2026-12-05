package httpapi

import (
	"encoding/json"
	"errors"
	"net/http"
	"regexp"
	"strings"
	"time"
)

var legalHoldReasonCodePattern = regexp.MustCompile(`^[A-Z0-9_]{1,64}$`)

type legalHoldCreateRequest struct {
	ScopeType       string   `json:"scope_type"`
	ScopeID         string   `json:"scope_id,omitempty"`
	DataCategories  []string `json:"data_categories"`
	ReasonReference string   `json:"reason_reference"`
	ReviewAfter     string   `json:"review_after"`
	ExpiresAt       string   `json:"expires_at,omitempty"`
}

type legalHoldReviewRequest struct {
	ReviewAfter string `json:"review_after"`
}

type legalHoldReleaseRequest struct {
	ReleaseReasonCode string `json:"release_reason_code"`
}

func (s *Server) legalHoldRegistry(w http.ResponseWriter) (LegalHoldRegistry, bool) {
	registry, ok := s.store.(LegalHoldRegistry)
	if !ok {
		writeError(w, http.StatusServiceUnavailable, "LEGAL_HOLD_REGISTRY_UNAVAILABLE", "Legal hold registry is unavailable")
		return nil, false
	}
	return registry, true
}

func (s *Server) createLegalHold(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeOperationsAdmin)
	if !ok { return }
	if principal.ActorRef == "" {
		writeError(w, http.StatusForbidden, "OPERATOR_IDENTITY_REQUIRED", "A stable operator identity is required")
		return
	}
	var request legalHoldCreateRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 16*1024))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil || ensureJSONEOF(decoder) != nil {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD", "Legal hold request must be one bounded JSON object")
		return
	}
	if request.ScopeType != "tenant" && request.ScopeType != "asset" && request.ScopeType != "session" {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_SCOPE", "scope_type must be tenant, asset or session")
		return
	}
	if request.ScopeType == "tenant" {
		if request.ScopeID != "" {
			writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_SCOPE", "tenant scope must not include scope_id")
			return
		}
	} else if !isUUID(request.ScopeID) {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_SCOPE", "asset and session scopes require a UUID scope_id")
		return
	}
	if len(request.DataCategories) == 0 || len(request.DataCategories) > 5 {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_CATEGORIES", "one to five explicit data categories are required")
		return
	}
	allowed := map[string]bool{
		"audio_transcript_content": true,
		"request_metadata": true,
		"summarized_usage": true,
		"external_provider_data": true,
		"all_provider_data": true,
	}
	seen := make(map[string]bool, len(request.DataCategories))
	for _, category := range request.DataCategories {
		if !allowed[category] || seen[category] {
			writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_CATEGORIES", "data_categories contains an unsupported or duplicate category")
			return
		}
		seen[category] = true
	}
	request.ReasonReference = strings.TrimSpace(request.ReasonReference)
	if request.ReasonReference == "" || len(request.ReasonReference) > 256 {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_REASON", "reason_reference must contain 1 to 256 characters")
		return
	}
	reviewAfter, err := time.Parse(time.RFC3339, request.ReviewAfter)
	if err != nil || !reviewAfter.After(time.Now().UTC()) {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_REVIEW_DATE", "review_after must be a future RFC3339 timestamp")
		return
	}
	var expiresAt *time.Time
	if request.ExpiresAt != "" {
		parsed, parseErr := time.Parse(time.RFC3339, request.ExpiresAt)
		if parseErr != nil || !parsed.After(time.Now().UTC()) || parsed.Before(reviewAfter) {
			writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_EXPIRY", "expires_at must be future RFC3339 and not precede review_after")
			return
		}
		expiresAt = &parsed
	}
	registry, ok := s.legalHoldRegistry(w)
	if !ok { return }
	holdID, err := newUUID()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to register legal hold")
		return
	}
	result, err := registry.CreateLegalHold(r.Context(), principal.TenantID, holdID, principal.ActorRef, LegalHoldInput{
		ScopeType: request.ScopeType, ScopeID: request.ScopeID, DataCategories: request.DataCategories,
		ReasonReference: request.ReasonReference, ReviewAfter: reviewAfter, ExpiresAt: expiresAt,
	})
	if err != nil {
		writeLegalHoldStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusCreated, result)
}

func (s *Server) getLegalHold(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeOperationsAdmin)
	if !ok { return }
	if !isUUID(r.PathValue("hold_id")) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Legal hold was not found")
		return
	}
	registry, ok := s.legalHoldRegistry(w)
	if !ok { return }
	result, err := registry.GetLegalHold(r.Context(), principal.TenantID, r.PathValue("hold_id"))
	if err != nil {
		writeLegalHoldStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, result)
}

func (s *Server) reviewLegalHold(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeOperationsAdmin)
	if !ok { return }
	if principal.ActorRef == "" || !isUUID(r.PathValue("hold_id")) {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD", "A stable operator identity and valid hold UUID are required")
		return
	}
	var request legalHoldReviewRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4*1024))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil || ensureJSONEOF(decoder) != nil {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_REVIEW", "Review request must be one bounded JSON object")
		return
	}
	reviewAfter, err := time.Parse(time.RFC3339, request.ReviewAfter)
	if err != nil || !reviewAfter.After(time.Now().UTC()) {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_REVIEW_DATE", "review_after must be a future RFC3339 timestamp")
		return
	}
	registry, ok := s.legalHoldRegistry(w)
	if !ok { return }
	result, err := registry.ReviewLegalHold(r.Context(), principal.TenantID, r.PathValue("hold_id"), principal.ActorRef, reviewAfter)
	if err != nil {
		writeLegalHoldStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, result)
}

func (s *Server) releaseLegalHold(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeOperationsAdmin)
	if !ok { return }
	if principal.ActorRef == "" || !isUUID(r.PathValue("hold_id")) {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD", "A stable operator identity and valid hold UUID are required")
		return
	}
	var request legalHoldReleaseRequest
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, 4*1024))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&request); err != nil || ensureJSONEOF(decoder) != nil ||
		!legalHoldReasonCodePattern.MatchString(request.ReleaseReasonCode) {
		writeError(w, http.StatusBadRequest, "INVALID_LEGAL_HOLD_RELEASE", "release_reason_code must be a bounded uppercase reason code")
		return
	}
	registry, ok := s.legalHoldRegistry(w)
	if !ok { return }
	result, err := registry.ReleaseLegalHold(r.Context(), principal.TenantID, r.PathValue("hold_id"), principal.ActorRef, request.ReleaseReasonCode)
	if err != nil {
		writeLegalHoldStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, result)
}

func writeLegalHoldStoreError(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, ErrNotFound):
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Legal hold or scoped resource was not found")
	case errors.Is(err, ErrConflict):
		writeError(w, http.StatusConflict, "LEGAL_HOLD_STATE_CONFLICT", "Legal hold is not in a state that permits this operation")
	default:
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Legal hold operation could not be completed")
	}
}

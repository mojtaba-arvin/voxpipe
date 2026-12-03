package httpapi

import (
	"net/http"
)

func (s *Server) requestIngestionErasure(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeIngestionErase)
	if !ok {
		return
	}
	sessionID := r.PathValue("session_id")
	if !isUUID(sessionID) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Ingestion session was not found")
		return
	}
	idempotencyKey := r.Header.Get("Idempotency-Key")
	if !idempotencyPattern.MatchString(idempotencyKey) {
		writeError(w, http.StatusBadRequest, "INVALID_IDEMPOTENCY_KEY", "A valid Idempotency-Key header is required")
		return
	}
	erasureID, err := newUUID()
	if err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Unable to schedule erasure")
		return
	}
	result, created, err := s.store.RequestErasure(r.Context(), principal.TenantID, sessionID, erasureID, idempotencyKey)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	status := http.StatusOK
	if created {
		status = http.StatusAccepted
	}
	writeJSON(w, status, result)
}

func (s *Server) getIngestionErasure(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeIngestionErase)
	if !ok {
		return
	}
	erasureID := r.PathValue("erasure_id")
	if !isUUID(erasureID) {
		writeError(w, http.StatusNotFound, "NOT_FOUND", "Erasure request was not found")
		return
	}
	result, err := s.store.GetErasure(r.Context(), principal.TenantID, erasureID)
	if err != nil {
		writeStoreError(w, err)
		return
	}
	w.Header().Set("Cache-Control", "no-store")
	writeJSON(w, http.StatusOK, result)
}

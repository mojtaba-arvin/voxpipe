package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"strings"
)

const maxEvidenceRequestBytes = 16 * 1024
const maxEvidenceResponseBytes = 64 * 1024

type EvidenceReference struct {
	SchemaVersion    string `json:"schema_version"`
	TranscriptID    string `json:"transcript_id"`
	TranscriptRevision int `json:"transcript_revision"`
	SegmentID       string `json:"segment_id"`
	StartChar       int `json:"start_char"`
	EndChar         int `json:"end_char"`
	Quote           string `json:"quote"`
	WordStartIndex  *int `json:"word_start_index,omitempty"`
	WordEndIndex    *int `json:"word_end_index,omitempty"`
}

type EvidenceResolutionStore interface {
	ResolveEvidence(context.Context, string, EvidenceReference) (map[string]any, error)
}

var (
	ErrEvidenceUnavailable = errors.New("evidence source unavailable")
	ErrEvidenceInvalid = errors.New("evidence reference invalid")
)

// POST /v1/evidence/resolve. Tenant identity is derived only from the
// authenticated principal; the request contains no tenant or storage locator.
func (s *Server) resolveEvidence(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeTranscriptRead)
	if !ok {
		return
	}
	decoder := json.NewDecoder(http.MaxBytesReader(w, r.Body, maxEvidenceRequestBytes))
	decoder.DisallowUnknownFields()
	var reference EvidenceReference
	if err := decoder.Decode(&reference); err != nil || ensureJSONEOF(decoder) != nil {
		writeError(w, http.StatusBadRequest, "INVALID_EVIDENCE_REFERENCE", "Request must contain exactly one valid evidence reference")
		return
	}
	reference.TranscriptID = strings.ToLower(strings.TrimSpace(reference.TranscriptID))
	reference.SegmentID = strings.ToLower(strings.TrimSpace(reference.SegmentID))
	if reference.SchemaVersion != "1.0.0" ||
		!isUUID(reference.TranscriptID) || !isUUID(reference.SegmentID) ||
		reference.TranscriptRevision < 1 ||
		reference.StartChar < 0 || reference.EndChar <= reference.StartChar ||
		reference.EndChar-reference.StartChar > 4096 ||
		len([]rune(reference.Quote)) < 1 || len([]rune(reference.Quote)) > 4096 ||
		(reference.WordStartIndex == nil) != (reference.WordEndIndex == nil) ||
		(reference.WordStartIndex != nil && (*reference.WordStartIndex < 0 || *reference.WordEndIndex <= *reference.WordStartIndex || *reference.WordEndIndex-*reference.WordStartIndex > 1000)) {
		writeError(w, http.StatusBadRequest, "INVALID_EVIDENCE_REFERENCE", "Evidence reference fields or version are outside the supported bounds")
		return
	}
	store, supported := s.store.(EvidenceResolutionStore)
	if !supported {
		writeError(w, http.StatusServiceUnavailable, "EVIDENCE_RESOLUTION_UNAVAILABLE", "Evidence resolution is not enabled by this API store")
		return
	}
	result, err := store.ResolveEvidence(r.Context(), principal.TenantID, reference)
	switch {
	case errors.Is(err, ErrNotFound):
		writeError(w, http.StatusNotFound, "EVIDENCE_NOT_FOUND", "The requested evidence source was not found in this tenant")
		return
	case errors.Is(err, ErrEvidenceInvalid):
		writeError(w, http.StatusUnprocessableEntity, "EVIDENCE_REFERENCE_INVALID", "The evidence reference does not match the immutable transcript source")
		return
	case errors.Is(err, ErrEvidenceUnavailable):
		writeError(w, http.StatusGone, "EVIDENCE_UNAVAILABLE", "The source is expired, erased, deleting, or otherwise unavailable")
		return
	case err != nil:
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Evidence resolution could not be completed")
		return
	}
	encoded, err := json.Marshal(result)
	if err != nil || len(encoded) > maxEvidenceResponseBytes {
		writeError(w, http.StatusRequestEntityTooLarge, "EVIDENCE_RESULT_TOO_LARGE", "The evidence resolution exceeds the response limit")
		return
	}
	metadata := map[string]any{"revision": reference.TranscriptRevision}
	if principal.ActorRef != "" {
		metadata["actor_ref"] = principal.ActorRef
	}
	if err := s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "evidence.resolve", "succeeded", "", metadata); err != nil {
		writeError(w, http.StatusInternalServerError, "INTERNAL_ERROR", "Evidence resolution could not be audited")
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func evidenceReferenceForSegment(transcriptID string, revisionValue any, segmentID, quote string, startChar int) map[string]any {
	revision64, ok := numberInt64(revisionValue)
	if !ok || revision64 < 1 || !isUUID(transcriptID) || !isUUID(segmentID) {
		return nil
	}
	length := len([]rune(quote))
	if length < 1 || length > 4096 || startChar < 0 {
		return nil
	}
	return map[string]any{
		"schema_version": "1.0.0",
		"transcript_id": strings.ToLower(transcriptID),
		"transcript_revision": int(revision64),
		"segment_id": strings.ToLower(segmentID),
		"start_char": startChar,
		"end_char": startChar + length,
		"quote": quote,
	}
}

func attachStructuredEvidenceReferences(response map[string]any) {
	result, ok := response["result"].(map[string]any)
	if !ok {
		return
	}
	transcriptID, _ := response["transcript_id"].(string)
	revision := response["revision"]
	for _, collection := range []string{"entities", "events", "topics", "relations", "action_items"} {
		claims, _ := result[collection].([]any)
		for _, rawClaim := range claims {
			claim, ok := rawClaim.(map[string]any)
			if !ok { continue }
			evidence, _ := claim["evidence"].([]any)
			for _, rawSpan := range evidence {
				span, ok := rawSpan.(map[string]any)
				if !ok { continue }
				segmentID, _ := span["segment_id"].(string)
				quote, _ := span["quote"].(string)
				start64, startOK := numberInt64(span["start_char"])
				end64, endOK := numberInt64(span["end_char"])
				if !startOK || !endOK || start64 < 0 || end64 <= start64 || end64-start64 > 4096 {
					continue
				}
				reference := evidenceReferenceForSegment(transcriptID, revision, segmentID, quote, int(start64))
				if reference == nil || int64(reference["end_char"].(int)) != end64 {
					continue
				}
				startWord, hasStart := span["word_start_index"]
				endWord, hasEnd := span["word_end_index"]
				if (hasStart && startWord != nil) || (hasEnd && endWord != nil) {
					startIndex, startValid := numberInt64(startWord)
					endIndex, endValid := numberInt64(endWord)
					if !hasStart || !hasEnd || !startValid || !endValid || startIndex < 0 || endIndex <= startIndex || endIndex-startIndex > 1000 {
						continue
					}
					reference["word_start_index"] = int(startIndex)
					reference["word_end_index"] = int(endIndex)
				}
				span["evidence_reference"] = reference
			}
		}
	}
}

func attachRetrievalEvidenceReferences(response map[string]any) {
	items, _ := response["items"].([]any)
	for _, rawItem := range items {
		item, ok := rawItem.(map[string]any)
		if !ok { continue }
		transcriptID, _ := item["transcript_id"].(string)
		segmentID, _ := item["segment_id"].(string)
		quote, _ := item["text"].(string)
		reference := evidenceReferenceForSegment(transcriptID, item["revision"], segmentID, quote, 0)
		if reference != nil {
			item["evidence_reference"] = reference
		}
	}
}

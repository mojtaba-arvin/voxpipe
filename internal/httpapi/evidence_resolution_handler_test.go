package httpapi

import (
	"context"
	"encoding/json"
	"strings"
	"testing"
)

type evidenceResolutionMemoryStore struct {
	*memoryStore
	result map[string]any
	err error
	tenantID string
	reference EvidenceReference
}

func (m *evidenceResolutionMemoryStore) ResolveEvidence(_ context.Context, tenantID string, reference EvidenceReference) (map[string]any, error) {
	m.tenantID = tenantID
	m.reference = reference
	if m.err != nil {
		return nil, m.err
	}
	return cloneMap(m.result), nil
}

func TestResolveEvidenceUsesAuthenticatedTenantAndAuditsOnlyBoundedMetadata(t *testing.T) {
	server, base, tenantID, token := testServer(t)
	store := &evidenceResolutionMemoryStore{
		memoryStore: base,
		result: map[string]any{
			"schema_version": "1.0.0",
			"reference": map[string]any{"quote": "hello"},
			"time_range": map[string]any{"start_ms": int64(10), "end_ms": int64(20)},
		},
	}
	server.store = store
	body, _ := json.Marshal(EvidenceReference{
		SchemaVersion: "1.0.0",
		TranscriptID: "22222222-2222-4222-8222-222222222222",
		TranscriptRevision: 3,
		SegmentID: "33333333-3333-4333-8333-333333333333",
		StartChar: 0,
		EndChar: 5,
		Quote: "hello",
	})
	response := request(server.Handler(), "POST", "/v1/evidence/resolve", token, body)
	if response.Code != 200 {
		t.Fatalf("resolve: got %d: %s", response.Code, response.Body.String())
	}
	if store.tenantID != tenantID {
		t.Fatalf("tenant came from request instead of authenticated principal: %q", store.tenantID)
	}
	if store.reference.TranscriptRevision != 3 || store.reference.Quote != "hello" {
		t.Fatalf("unexpected evidence reference passed to store: %#v", store.reference)
	}
	if len(base.auditEvents) != 1 || base.auditEvents[0]["event_type"] != "evidence.resolve" {
		t.Fatalf("expected one bounded evidence audit event, got %#v", base.auditEvents)
	}
	metadata, _ := base.auditEvents[0]["metadata"].(map[string]any)
	if _, exists := metadata["quote"]; exists {
		t.Fatalf("audit metadata must not contain transcript quote: %#v", metadata)
	}
	if _, exists := metadata["segment_id"]; exists {
		t.Fatalf("audit metadata must not contain segment identifiers: %#v", metadata)
	}
}

func TestResolveEvidenceRejectsInvalidOffsetsBeforeStoreAccess(t *testing.T) {
	server, base, _, token := testServer(t)
	store := &evidenceResolutionMemoryStore{memoryStore: base}
	server.store = store
	body := []byte(`{"schema_version":"1.0.0","transcript_id":"22222222-2222-4222-8222-222222222222","transcript_revision":1,"segment_id":"33333333-3333-4333-8333-333333333333","start_char":4,"end_char":2,"quote":"bad"}`)
	response := request(server.Handler(), "POST", "/v1/evidence/resolve", token, body)
	if response.Code != 400 {
		t.Fatalf("invalid reference: got %d: %s", response.Code, response.Body.String())
	}
	if store.tenantID != "" {
		t.Fatalf("store was called for invalid offsets: %#v", store.reference)
	}
}

func TestResolveEvidenceReturnsNotFoundWithoutCrossTenantDisclosure(t *testing.T) {
	server, base, _, token := testServer(t)
	server.store = &evidenceResolutionMemoryStore{memoryStore: base, err: ErrNotFound}
	body := []byte(`{"schema_version":"1.0.0","transcript_id":"22222222-2222-4222-8222-222222222222","transcript_revision":1,"segment_id":"33333333-3333-4333-8333-333333333333","start_char":0,"end_char":1,"quote":"x"}`)
	response := request(server.Handler(), "POST", "/v1/evidence/resolve", token, body)
	if response.Code != 404 {
		t.Fatalf("not found: got %d: %s", response.Code, response.Body.String())
	}
	if got := decodeResponse(t, response)["code"]; got != "EVIDENCE_NOT_FOUND" {
		t.Fatalf("unexpected error code: %v", got)
	}
}

func TestResolveEvidenceReturnsInvalidWhenSourceQuoteDoesNotMatch(t *testing.T) {
	server, base, _, token := testServer(t)
	server.store = &evidenceResolutionMemoryStore{memoryStore: base, err: ErrEvidenceInvalid}
	body := []byte(`{"schema_version":"1.0.0","transcript_id":"22222222-2222-4222-8222-222222222222","transcript_revision":1,"segment_id":"33333333-3333-4333-8333-333333333333","start_char":0,"end_char":1,"quote":"x"}`)
	response := request(server.Handler(), "POST", "/v1/evidence/resolve", token, body)
	if response.Code != 422 {
		t.Fatalf("invalid source reference: got %d: %s", response.Code, response.Body.String())
	}
	if got := decodeResponse(t, response)["code"]; got != "EVIDENCE_REFERENCE_INVALID" {
		t.Fatalf("unexpected error code: %v", got)
	}
}

func TestResolveEvidenceFailsClosedForErasedOrHeldSource(t *testing.T) {
	server, base, _, token := testServer(t)
	server.store = &evidenceResolutionMemoryStore{memoryStore: base, err: ErrEvidenceUnavailable}
	body := []byte(`{"schema_version":"1.0.0","transcript_id":"22222222-2222-4222-8222-222222222222","transcript_revision":1,"segment_id":"33333333-3333-4333-8333-333333333333","start_char":0,"end_char":1,"quote":"x"}`)
	response := request(server.Handler(), "POST", "/v1/evidence/resolve", token, body)
	if response.Code != 410 {
		t.Fatalf("unavailable source: got %d: %s", response.Code, response.Body.String())
	}
	if got := decodeResponse(t, response)["code"]; got != "EVIDENCE_UNAVAILABLE" {
		t.Fatalf("unexpected error code: %v", got)
	}
}

func TestResolveEvidenceRequiresTranscriptReadScope(t *testing.T) {
	server, _, _, _ := testServer(t)
	response := request(server.Handler(), "POST", "/v1/evidence/resolve", "", []byte("{}"))
	if response.Code != 401 {
		t.Fatalf("unauthenticated request: got %d", response.Code)
	}
}


func TestEvidenceReferenceForSegmentUsesUnicodeCodePointOffsets(t *testing.T) {
	reference := evidenceReferenceForSegment(
		"22222222-2222-4222-8222-222222222222",
		1,
		"33333333-3333-4333-8333-333333333333",
		"سلام",
		0,
	)
	if reference == nil {
		t.Fatal("expected a canonical evidence reference")
	}
	if reference["end_char"] != 4 || reference["quote"] != "سلام" {
		t.Fatalf("reference did not use Unicode code-point offsets: %#v", reference)
	}
	if evidenceReferenceForSegment(
		"22222222-2222-4222-8222-222222222222", 1,
		"33333333-3333-4333-8333-333333333333", strings.Repeat("x", 4097), 0,
	) != nil {
		t.Fatal("oversized segment should not produce a bounded public reference")
	}
}

func TestStructuredExtractionAndRetrievalExposeCanonicalEvidenceReferences(t *testing.T) {
	transcriptID := "22222222-2222-4222-8222-222222222222"
	segmentID := "33333333-3333-4333-8333-333333333333"
	extraction := map[string]any{
		"transcript_id": transcriptID,
		"revision": 2,
		"result": map[string]any{
			"events": []any{
				map[string]any{
					"evidence": []any{
						map[string]any{"segment_id": segmentID, "start_char": 0, "end_char": 4, "quote": "سلام"},
					},
				},
			},
		},
	}
	attachStructuredEvidenceReferences(extraction)
	claims := extraction["result"].(map[string]any)["events"].([]any)
	span := claims[0].(map[string]any)["evidence"].([]any)[0].(map[string]any)
	reference := span["evidence_reference"].(map[string]any)
	if reference["transcript_revision"] != 2 || reference["quote"] != "سلام" {
		t.Fatalf("structured extraction reference is not revision-bound: %#v", reference)
	}

	retrieval := map[string]any{
		"items": []any{
			map[string]any{
				"transcript_id": transcriptID,
				"revision": 2,
				"segment_id": segmentID,
				"text": "سلام",
			},
		},
	}
	attachRetrievalEvidenceReferences(retrieval)
	hit := retrieval["items"].([]any)[0].(map[string]any)
	hitReference := hit["evidence_reference"].(map[string]any)
	if hitReference["transcript_revision"] != 2 || hitReference["end_char"] != 4 {
		t.Fatalf("retrieval reference is not canonical: %#v", hitReference)
	}
}

func TestOnlyEvidenceSeparatorsAcceptsUnicodeFormatSeparators(t *testing.T) {
	if !onlyEvidenceSeparators(" \u200c،\t") {
		t.Fatal("Unicode format separators, punctuation and whitespace should be accepted between aligned words")
	}
	if onlyEvidenceSeparators("سلام") {
		t.Fatal("letters must not be treated as separators")
	}
}

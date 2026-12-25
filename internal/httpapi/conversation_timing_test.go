package httpapi

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"net/http"
	"testing"
)

const (
	timingTranscript = "11111111-1111-4111-8111-111111111111"
	timingAsset = "22222222-2222-4222-8222-222222222222"
	timingSpeakerA = "33333333-3333-4333-8333-333333333333"
	timingSpeakerB = "44444444-4444-4444-8444-444444444444"
	timingTurnA = "55555555-5555-4555-8555-555555555555"
	timingTurnB = "66666666-6666-4666-8666-666666666666"
	timingSegmentA = "77777777-7777-4777-8777-777777777777"
	timingSegmentB = "88888888-8888-4888-8888-888888888888"
)

type conversationTimingTestStore struct {
	*memoryStore
	timeline map[string]any
	tenantID string
}

func (s *conversationTimingTestStore) GetConversationTimeline(_ context.Context, tenantID, transcriptID string, revision *int) (map[string]any, error) {
	if tenantID != s.tenantID || transcriptID != timingTranscript {
		return nil, ErrNotFound
	}
	if revision != nil && *revision != 3 {
		return nil, ErrNotFound
	}
	return s.timeline, nil
}

func conversationTimingFixture() map[string]any {
	return map[string]any{
		"schema_version": "1.0.0",
		"conversation_id": timingTranscript,
		"asset_id": timingAsset,
		"transcript_id": timingTranscript,
		"transcript_revision": 3,
		"duration_ms": int64(5000),
		"turns": []map[string]any{
			{
				"turn_id": timingTurnA, "start_ms": int64(0), "end_ms": int64(1000),
				"speaker_id": timingSpeakerA, "speaker_state": "assigned",
				"source_segment_ids": []string{timingSegmentA},
				"_source_segment_texts": map[string]string{timingSegmentA: "hello there"},
				"overlap_group_id": nil,
			},
			{
				"turn_id": timingTurnB, "start_ms": int64(2000), "end_ms": int64(2500),
				"speaker_id": timingSpeakerB, "speaker_state": "assigned",
				"source_segment_ids": []string{timingSegmentB},
				"_source_segment_texts": map[string]string{timingSegmentB: "good morning"},
				"overlap_group_id": nil,
			},
		},
	}
}

func TestConversationTimingAnnotationsEndpointPaginatesAndAudits(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	server.store = &conversationTimingTestStore{
		memoryStore: memory, tenantID: tenantID, timeline: conversationTimingFixture(),
	}
	response := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+timingTranscript+"/timing-annotations?revision=3&type=response_latency&limit=1&offset=0",
		token, nil)
	if response.Code != http.StatusOK {
		t.Fatalf("timing annotations failed: %d %s", response.Code, response.Body.String())
	}
	body := decodeResponse(t, response)
	if body["transcript_revision"] != float64(3) || body["total"] != float64(1) {
		t.Fatalf("revision or total missing: %#v", body)
	}
	items := body["items"].([]any)
	if len(items) != 1 {
		t.Fatalf("expected one paginated annotation, got %#v", items)
	}
	item := items[0].(map[string]any)
	if item["annotation_type"] != "response_latency" || item["duration_ms"] != float64(1000) {
		t.Fatalf("unexpected timing result: %#v", item)
	}
	references := item["evidence_references"].([]any)
	if len(references) != 2 {
		t.Fatalf("expected source evidence references, got %#v", references)
	}
	for _, private := range []string{"tenant_id", "audio_sha256", "storage", "object_key"} {
		if _, exists := item[private]; exists {
			t.Fatalf("private field %q leaked", private)
		}
	}
	if len(memory.auditEvents) != 1 || memory.auditEvents[0]["event_type"] != "conversation.timing_annotations.read" {
		t.Fatalf("successful read was not audited: %#v", memory.auditEvents)
	}
}

func TestConversationTimingAnnotationsEndpointFiltersAndRejectsInvalidQueries(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	server.store = &conversationTimingTestStore{
		memoryStore: memory, tenantID: tenantID, timeline: conversationTimingFixture(),
	}
	filtered := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+timingTranscript+"/timing-annotations?type=response_latency&speaker_id="+timingSpeakerA,
		token, nil)
	if filtered.Code != http.StatusOK || decodeResponse(t, filtered)["total"] != float64(1) {
		t.Fatalf("speaker/type filter failed: %d %s", filtered.Code, filtered.Body.String())
	}
	for _, path := range []string{
		"/v1/transcripts/" + timingTranscript + "/timing-annotations?type=emotion",
		"/v1/transcripts/" + timingTranscript + "/timing-annotations?limit=101",
		"/v1/transcripts/" + timingTranscript + "/timing-annotations?start_ms=2000&end_ms=1000",
		"/v1/transcripts/not-a-uuid/timing-annotations",
	} {
		response := request(server.Handler(), http.MethodGet, path, token, nil)
		if response.Code != http.StatusBadRequest {
			t.Fatalf("invalid query %q returned %d: %s", path, response.Code, response.Body.String())
		}
	}
}

func TestConversationTimingAnnotationsRequireTranscriptReadScope(t *testing.T) {
	server, memory, tenantID, _ := testServer(t)
	server.store = &conversationTimingTestStore{
		memoryStore: memory, tenantID: tenantID, timeline: conversationTimingFixture(),
	}
	token := "voxpipe-ingestion-only-token"
	digest := sha256.Sum256([]byte(token))
	auth, err := NewStaticTokenAuthenticator([]string{
		hex.EncodeToString(digest[:]) + ":" + tenantID + ":ingestion:read",
	})
	if err != nil { t.Fatal(err) }
	server.auth = auth
	response := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+timingTranscript+"/timing-annotations", token, nil)
	if response.Code != http.StatusForbidden {
		t.Fatalf("token without transcript:read unexpectedly accessed annotations: %d %s", response.Code, response.Body.String())
	}
}

func TestConversationTimingDerivationAbstainsForOverlapAndUnknownSpeaker(t *testing.T) {
	value := conversationTimingFixture()
	turns := value["turns"].([]map[string]any)
	turns[1]["start_ms"] = int64(500)
	turns[1]["overlap_group_id"] = timingTurnA
	turns[0]["overlap_group_id"] = timingTurnA
	annotations := deriveConversationTimingAnnotations(value)
	found := false
	for _, item := range annotations {
		if item["annotation_type"] == "response_latency" {
			found = true
			if item["availability"] != "unavailable" || item["reason_code"] != "OVERLAPPING_TURNS" {
				t.Fatalf("overlap must abstain: %#v", item)
			}
		}
	}
	if !found { t.Fatal("expected unavailable response-latency annotation") }
	for _, item := range annotations {
		if item["annotation_type"] == "overlap" && item["overlap_kind"] != "overlapping_entry" {
			t.Fatalf("later overlapping speaker entry must be identified without claiming intent: %#v", item)
		}
	}
}

func TestConversationTimingAnnotationsReturnsEmptyForSilentTranscript(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	fixture := conversationTimingFixture()
	fixture["turns"] = []map[string]any{}
	server.store = &conversationTimingTestStore{
		memoryStore: memory, tenantID: tenantID, timeline: fixture,
	}
	response := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+timingTranscript+"/timing-annotations", token, nil)
	if response.Code != http.StatusOK {
		t.Fatalf("silent transcript should return an empty result: %d %s", response.Code, response.Body.String())
	}
	body := decodeResponse(t, response)
	if body["total"] != float64(0) || len(body["items"].([]any)) != 0 {
		t.Fatalf("silent transcript returned fabricated annotations: %#v", body)
	}
}

func TestConversationTimelineEndpointReturnsEvidenceAndPagination(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	server.store = &conversationTimingTestStore{
		memoryStore: memory, tenantID: tenantID, timeline: conversationTimingFixture(),
	}
	response := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+timingTranscript+"/conversation-timeline?limit=1&offset=0",
		token, nil)
	if response.Code != http.StatusOK {
		t.Fatalf("conversation timeline failed: %d %s", response.Code, response.Body.String())
	}
	body := decodeResponse(t, response)
	if body["conversation_id"] != timingTranscript || body["transcript_revision"] != float64(3) {
		t.Fatalf("timeline identity missing: %#v", body)
	}
	turns := body["turns"].([]any)
	if len(turns) != 1 || body["pagination"].(map[string]any)["total"] != float64(2) {
		t.Fatalf("timeline pagination failed: %#v", body)
	}
	turn := turns[0].(map[string]any)
	if len(turn["evidence_references"].([]any)) != 1 {
		t.Fatalf("turn evidence reference missing: %#v", turn)
	}
	if len(memory.auditEvents) != 1 || memory.auditEvents[0]["event_type"] != "conversation.timeline.read" {
		t.Fatalf("timeline read was not audited: %#v", memory.auditEvents)
	}
}

func TestConversationTimelineEndpointSupportsSpeakerAndTimeFilters(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	server.store = &conversationTimingTestStore{
		memoryStore: memory, tenantID: tenantID, timeline: conversationTimingFixture(),
	}
	response := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+timingTranscript+"/conversation-timeline?speaker_id="+timingSpeakerB+"&start_ms=1500&end_ms=3000",
		token, nil)
	if response.Code != http.StatusOK {
		t.Fatalf("filtered conversation timeline failed: %d %s", response.Code, response.Body.String())
	}
	body := decodeResponse(t, response)
	turns := body["turns"].([]any)
	if len(turns) != 1 || turns[0].(map[string]any)["speaker_id"] != timingSpeakerB {
		t.Fatalf("speaker/time filters failed: %#v", body)
	}
}

func TestConversationTimingAnnotationsReportsSilenceAndShortClipAbstention(t *testing.T) {
	value := conversationTimingFixture()
	annotations := deriveConversationTimingAnnotations(value)
	var silence map[string]any
	for _, item := range annotations {
		if item["annotation_type"] == "silence" { silence = item }
	}
	if silence == nil || silence["duration_ms"] != int64(1000) {
		t.Fatalf("global silence interval missing: %#v", annotations)
	}

	value["duration_ms"] = int64(500)
	turns := value["turns"].([]map[string]any)
	turns[0]["start_ms"], turns[0]["end_ms"] = int64(0), int64(200)
	turns[1]["start_ms"], turns[1]["end_ms"] = int64(300), int64(400)
	annotations = deriveConversationTimingAnnotations(value)
	for _, item := range annotations {
		if item["annotation_type"] == "response_latency" {
			if item["availability"] != "unavailable" || item["reason_code"] != "SHORT_CLIP" {
				t.Fatalf("short clip must abstain: %#v", item)
			}
			return
		}
	}
	t.Fatal("expected response-latency abstention for short clip")
}

func TestConversationTimingSingleSpeakerProducesPauseButNoResponseLatency(t *testing.T) {
	value := conversationTimingFixture()
	turns := value["turns"].([]map[string]any)
	turns[1]["speaker_id"] = timingSpeakerA
	turns[1]["start_ms"], turns[1]["end_ms"] = int64(1600), int64(2200)
	annotations := deriveConversationTimingAnnotations(value)
	hasPause, hasSilence, hasResponse := false, false, false
	for _, item := range annotations {
		switch item["annotation_type"] {
		case "pause":
			hasPause = true
		case "silence":
			hasSilence = true
		case "response_latency":
			hasResponse = true
		}
	}
	if !hasPause || !hasSilence || hasResponse {
		t.Fatalf("single-speaker timing semantics are incorrect: %#v", annotations)
	}
}

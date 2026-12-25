package httpapi

import (
	"context"
	"math"
	"net/http"
	"testing"
	"time"
)

const assessmentTranscript = "99999999-9999-4999-8999-999999999999"
const assessmentAsset = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
const assessmentSpeaker = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
const assessmentSegmentA = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
const assessmentSegmentB = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"

type transcriptAssessmentTestStore struct {
	*memoryStore
	tenantID string
	source map[string]any
}

func (s *transcriptAssessmentTestStore) GetTranscriptAssessment(_ context.Context, tenantID, transcriptID string, revision *int) (map[string]any, error) {
	if tenantID != s.tenantID || transcriptID != assessmentTranscript { return nil, ErrNotFound }
	if revision != nil && *revision != 2 { return nil, ErrNotFound }
	return s.source, nil
}

func assessmentFixture() map[string]any {
	return map[string]any{
		"transcript_id": assessmentTranscript,
		"transcript_revision": 2,
		"asset_id": assessmentAsset,
		"language": "en",
		"provider": "fixture",
		"model": "synthetic",
		"model_version": nil,
		"source_audio_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
		"generated_at": time.Date(2026, 12, 25, 0, 0, 0, 0, time.UTC),
		"duration_ms": int64(3000),
		"audio_quality": "acceptable",
		"words": []map[string]any{
			{"segment_id": assessmentSegmentA, "start_ms": int64(0), "end_ms": int64(200), "text": "one", "confidence": 0.9, "speaker_id": assessmentSpeaker},
			{"segment_id": assessmentSegmentA, "start_ms": int64(400), "end_ms": int64(600), "text": "two", "confidence": 0.8, "speaker_id": assessmentSpeaker},
			{"segment_id": assessmentSegmentB, "start_ms": int64(800), "end_ms": int64(1000), "text": "three", "confidence": 0.7, "speaker_id": assessmentSpeaker},
		},
	}
}

func TestTranscriptAssessmentEndpointReturnsEvidenceBoundFeatures(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	server.store = &transcriptAssessmentTestStore{memoryStore: memory, tenantID: tenantID, source: assessmentFixture()}
	response := request(server.Handler(), http.MethodGet,
		"/v1/transcripts/"+assessmentTranscript+"/assessment?revision=2&feature=speaking_rate", token, nil)
	if response.Code != http.StatusOK {
		t.Fatalf("assessment failed: %d %s", response.Code, response.Body.String())
	}
	body := decodeResponse(t, response)
	if body["provider"] != "fixture" || body["model"] != "synthetic" || body["transcript_revision"] != float64(2) {
		t.Fatalf("assessment provenance missing: %#v", body)
	}
	features := body["features"].([]any)
	if len(features) != 1 { t.Fatalf("feature filter returned %#v", features) }
	item := features[0].(map[string]any)
	if item["feature"] != "speaking_rate" || item["value"] != float64(60) || item["normalization"] != "full_source_duration_minutes" {
		t.Fatalf("unexpected speaking rate: %#v", item)
	}
	confidence, _ := item["confidence"].(float64)
	if item["confidence_state"] != "provider_reported_not_calibrated" || math.Abs(confidence-0.8) > 1e-9 {
		t.Fatalf("provider confidence was not labelled: %#v", item)
	}
	if len(memory.auditEvents) != 1 || memory.auditEvents[0]["event_type"] != "speech.assessment.read" {
		t.Fatalf("assessment read was not audited: %#v", memory.auditEvents)
	}
}

func TestTranscriptAssessmentEndpointRejectsInvalidFeaturesAndRevision(t *testing.T) {
	server, memory, tenantID, token := testServer(t)
	server.store = &transcriptAssessmentTestStore{memoryStore: memory, tenantID: tenantID, source: assessmentFixture()}
	for _, path := range []string{
		"/v1/transcripts/"+assessmentTranscript+"/assessment?feature=emotion",
		"/v1/transcripts/"+assessmentTranscript+"/assessment?revision=0",
		"/v1/transcripts/not-a-uuid/assessment",
	} {
		response := request(server.Handler(), http.MethodGet, path, token, nil)
		if response.Code != http.StatusBadRequest {
			t.Fatalf("invalid assessment query %q returned %d: %s", path, response.Code, response.Body.String())
		}
	}
}


func TestTranscriptAssessmentEnglishDisfluencyProxies(t *testing.T) {
	source := assessmentFixture()
	words := source["words"].([]map[string]any)
	words[0]["text"] = "um"
	words[0]["start_ms"], words[0]["end_ms"] = int64(100), int64(200)
	words[1]["text"] = "hello"
	words[1]["start_ms"], words[1]["end_ms"] = int64(300), int64(400)
	words[2]["text"] = "hello"
	words[2]["start_ms"], words[2]["end_ms"] = int64(450), int64(550)
	result := deriveTranscriptAssessment(source)
	features := result["features"].([]map[string]any)
	values := map[string]map[string]any{}
	for _, item := range features { values[item["feature"].(string)] = item }
	if values["filler_count"]["availability"] != "available" || values["filler_count"]["value"] != 1 {
		t.Fatalf("English filler count missing: %#v", values["filler_count"])
	}
	if values["filler_rate_per_minute"]["value"] != 20.0 {
		t.Fatalf("unexpected filler rate: %#v", values["filler_rate_per_minute"])
	}
	if values["repetition_candidate_count"]["value"] != 1 {
		t.Fatalf("same-speaker repetition candidate missing: %#v", values["repetition_candidate_count"])
	}
	if values["disfluency_evidence"]["availability"] != "available" {
		t.Fatalf("English disfluency capability should be available: %#v", values["disfluency_evidence"])
	}

	source["language"] = "xx"
	result = deriveTranscriptAssessment(source)
	features = result["features"].([]map[string]any)
	for _, item := range features {
		if item["feature"] == "filler_count" && (item["availability"] != "unavailable" || item["reason_code"] != "UNSUPPORTED_LANGUAGE") {
			t.Fatalf("undeclared language must abstain: %#v", item)
		}
	}
}


func TestTranscriptAssessmentAbstainsForTrustedLowAudioQuality(t *testing.T) {
	source := assessmentFixture()
	source["audio_quality"] = "low"
	result := deriveTranscriptAssessment(source)
	for _, item := range result["features"].([]map[string]any) {
		if item["feature"] == "speaking_rate" || item["feature"] == "filler_count" {
			if item["availability"] != "unavailable" || item["reason_code"] != "LOW_AUDIO_QUALITY" {
				t.Fatalf("low-quality assessment must abstain: %#v", item)
			}
		}
	}
}

func TestTranscriptAssessmentAbstainsWhenSpeakerAttributionIsMissing(t *testing.T) {
	source := assessmentFixture()
	words := source["words"].([]map[string]any)
	for _, word := range words { word["speaker_id"] = nil }
	result := deriveTranscriptAssessment(source)
	features := result["features"].([]map[string]any)
	for _, feature := range features {
		if feature["feature"] == "pause_count" {
			if feature["availability"] != "unavailable" || feature["reason_code"] != "SPEAKER_UNAVAILABLE" {
				t.Fatalf("pause distribution must abstain without speaker attribution: %#v", feature)
			}
			return
		}
	}
	t.Fatal("pause_count feature missing")
}

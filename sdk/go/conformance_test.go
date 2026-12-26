package voxpipe

import (
	"encoding/json"
	"os"
	"testing"
)

type conformanceManifest struct {
	SchemaVersion string `json:"schema_version"`
	Cases []struct {
		ID string `json:"id"`
		Expect string `json:"expect"`
	} `json:"cases"`
}

func TestSharedConformanceManifestCoversClientInvariants(t *testing.T) {
	data, err := os.ReadFile("../../sdk/conformance/manifest.json")
	if err != nil { t.Fatal(err) }
	var manifest conformanceManifest
	if err := json.Unmarshal(data, &manifest); err != nil { t.Fatal(err) }
	if manifest.SchemaVersion != "1.0.0" { t.Fatalf("schema version = %q", manifest.SchemaVersion) }
	required := map[string]bool{
		"auth.bearer.required": false,
		"tenant.identity.server_owned": false,
		"idempotency.create_ingestion": false,
		"retry.transient": false,
		"retry.unsafe_post": false,
		"error.typed": false,
		"pagination.cursor": false,
		"search.transcript_segments": false,
		"workflow.ingestion_transcript_extraction_evidence_search": false,
	}
	for _, testCase := range manifest.Cases {
		if _, ok := required[testCase.ID]; ok { required[testCase.ID] = true }
	}
	for id, present := range required {
		if !present { t.Errorf("shared conformance case %q is missing", id) }
	}
}

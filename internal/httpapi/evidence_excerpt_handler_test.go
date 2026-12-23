package httpapi

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"strings"
	"testing"
)

type excerptMemoryStore struct {
	*memoryStore
	budgetErr    error
	guard        *EvidenceReadGuard
	reserveCalls int
	guardCalls   int
}

func (s *excerptMemoryStore) ReserveEvidenceExcerptBudget(context.Context, string, int) error {
	s.reserveCalls++
	return s.budgetErr
}

func (s *excerptMemoryStore) AcquireEvidenceReadGuard(context.Context, string, EvidenceReference) (*EvidenceReadGuard, error) {
	s.guardCalls++
	if s.guard == nil { return nil, ErrEvidenceUnavailable }
	return s.guard, nil
}

type excerptTestAudioReader struct {
	backend   string
	body      []byte
	headSize  int64
	headCalls int
	openCalls int
	headErr   error
	openErr   error
}

func (r *excerptTestAudioReader) Backend() string { return r.backend }
func (r *excerptTestAudioReader) Head(context.Context, string) (int64, error) {
	r.headCalls++
	if r.headErr != nil { return 0, r.headErr }
	if r.headSize != 0 { return r.headSize, nil }
	return int64(len(r.body)), nil
}
func (r *excerptTestAudioReader) Open(context.Context, string) (io.ReadCloser, error) {
	r.openCalls++
	if r.openErr != nil { return nil, r.openErr }
	return io.NopCloser(bytes.NewReader(r.body)), nil
}

type excerptTestProcessor struct {
	output []byte
	calls  int
	input  []byte
	err    error
}

func (p *excerptTestProcessor) Extract(_ context.Context, inputPath, outputPath string, _, _ int64, _ int, _, _ string, _ int64) (int64, error) {
	p.calls++
	if p.err != nil { return 0, p.err }
	input, err := os.ReadFile(inputPath)
	if err != nil { return 0, err }
	p.input = input
	if err := os.WriteFile(outputPath, p.output, 0600); err != nil { return 0, err }
	return int64(len(p.output)), nil
}

func excerptFixture(t *testing.T) (*Server, *memoryStore, string, string, *excerptMemoryStore, *excerptTestAudioReader, *excerptTestProcessor) {
	t.Helper()
	server, base, tenantID, token := testServer(t)
	source := []byte("bounded-source-audio")
	sum := sha256.Sum256(source)
	guard := &EvidenceReadGuard{
		SessionID: "33333333-3333-4333-8333-333333333333",
		Resolution: map[string]any{
			"time_range": map[string]any{"start_ms": int64(100), "end_ms": int64(600)},
		},
		Object: EvidenceAudioObject{
			AssetID: "22222222-2222-4222-8222-222222222222",
			Provider: "local",
			ObjectKey: "tenant/" + tenantID + "/assets/22222222-2222-4222-8222-222222222222/source",
			SHA256: hex.EncodeToString(sum[:]),
			SizeBytes: int64(len(source)),
			DurationMS: 1000,
			ContainerFormat: "wav",
			Codec: "pcm_s16le",
			MIMEType: "audio/wav",
			AudioTrackIndex: 0,
		},
	}
	store := &excerptMemoryStore{memoryStore: base, guard: guard}
	reader := &excerptTestAudioReader{backend: "local", body: source}
	processor := &excerptTestProcessor{output: []byte("RIFF-test-WAVE-excerpt")}
	server.store = store
	if err := server.SetEvidenceExcerptDependencies(reader, processor, DefaultEvidenceExcerptLimits()); err != nil {
		t.Fatal(err)
	}
	return server, base, tenantID, token, store, reader, processor
}

func excerptRequestBody(t *testing.T) []byte {
	t.Helper()
	body, err := json.Marshal(EvidenceExcerptRequest{
		EvidenceReference: EvidenceReference{
			SchemaVersion: "1.0.0",
			TranscriptID: "11111111-1111-4111-8111-111111111111",
			TranscriptRevision: 1,
			SegmentID: "44444444-4444-4444-8444-444444444444",
			StartChar: 0, EndChar: 5, Quote: "hello",
		},
		Format: "wav",
	})
	if err != nil { t.Fatal(err) }
	return body
}

func TestEvidenceExcerptHandlerStreamsBoundedPrivateAudioAndAuditsMetadataOnly(t *testing.T) {
	server, base, tenantID, token, store, reader, processor := excerptFixture(t)
	response := request(server.Handler(), "POST", "/v1/evidence/excerpt", token, excerptRequestBody(t))
	if response.Code != 200 {
		t.Fatalf("excerpt: got %d: %s", response.Code, response.Body.String())
	}
	if response.Header().Get("Content-Type") != "audio/wav" ||
		response.Header().Get("Cache-Control") != "no-store, private" ||
		response.Header().Get("Vary") != "Authorization" ||
		response.Header().Get("Location") != "" {
		t.Fatalf("unexpected excerpt response headers: %#v", response.Header())
	}
	if response.Header().Get("Content-Length") != "22" || !bytes.Equal(response.Body.Bytes(), processor.output) {
		t.Fatalf("excerpt bytes/length mismatch: headers=%v body=%q", response.Header(), response.Body.Bytes())
	}
	if store.reserveCalls != 1 || store.guardCalls != 1 || reader.headCalls != 1 || reader.openCalls != 1 || processor.calls != 1 {
		t.Fatalf("unexpected work sequence: budget=%d guard=%d head=%d open=%d processor=%d", store.reserveCalls, store.guardCalls, reader.headCalls, reader.openCalls, processor.calls)
	}
	if !bytes.Equal(processor.input, reader.body) {
		t.Fatalf("processor received wrong source bytes: %q", processor.input)
	}
	if len(base.auditEvents) != 2 {
		t.Fatalf("expected prepared and streamed audit events, got %#v", base.auditEvents)
	}
	for _, event := range base.auditEvents {
		metadata, _ := event["metadata"].(map[string]any)
		for _, forbidden := range []string{"quote", "transcript_text", "segment_id", "object_key", "storage_path", "audio_bytes", "credentials"} {
			if _, exists := metadata[forbidden]; exists {
				t.Fatalf("audit metadata contains %q: %#v", forbidden, metadata)
			}
		}
		if event["tenant_id"] != tenantID || event["asset_id"] != store.guard.Object.AssetID {
			t.Fatalf("audit event is not tenant/asset scoped: %#v", event)
		}
	}
}

func TestEvidenceExcerptHandlerEnforcesBudgetBeforeStorageRead(t *testing.T) {
	server, _, _, token, store, reader, processor := excerptFixture(t)
	store.budgetErr = ErrEvidenceExcerptRateLimited
	response := request(server.Handler(), "POST", "/v1/evidence/excerpt", token, excerptRequestBody(t))
	if response.Code != 429 || response.Header().Get("Retry-After") != "60" {
		t.Fatalf("rate-limited excerpt: got %d headers=%v body=%s", response.Code, response.Header(), response.Body.String())
	}
	if store.guardCalls != 0 || reader.headCalls != 0 || reader.openCalls != 0 || processor.calls != 0 {
		t.Fatal("rate-limited request reached source storage or transcoder")
	}
}

func TestEvidenceExcerptHandlerRejectsUnsupportedCodecBeforeStorageRead(t *testing.T) {
	server, _, _, token, store, reader, processor := excerptFixture(t)
	store.guard.Object.Codec = "unknown-codec"
	response := request(server.Handler(), "POST", "/v1/evidence/excerpt", token, excerptRequestBody(t))
	if response.Code != 415 {
		t.Fatalf("unsupported codec: got %d: %s", response.Code, response.Body.String())
	}
	if reader.headCalls != 0 || reader.openCalls != 0 || processor.calls != 0 {
		t.Fatal("unsupported codec reached storage or transcoder")
	}
}

func TestEvidenceExcerptHandlerRejectsOversizedSourceBeforeOpen(t *testing.T) {
	server, _, _, token, _, reader, processor := excerptFixture(t)
	limits := DefaultEvidenceExcerptLimits()
	limits.MaxSourceBytes = 4
	if err := server.SetEvidenceExcerptDependencies(reader, processor, limits); err != nil { t.Fatal(err) }
	response := request(server.Handler(), "POST", "/v1/evidence/excerpt", token, excerptRequestBody(t))
	if response.Code != 413 {
		t.Fatalf("oversized source: got %d: %s", response.Code, response.Body.String())
	}
	if reader.openCalls != 0 || processor.calls != 0 {
		t.Fatal("oversized source was opened or transcoded")
	}
}

func TestEvidenceExcerptHandlerRejectsDigestMismatchBeforeTranscoding(t *testing.T) {
	server, _, _, token, store, reader, processor := excerptFixture(t)
	store.guard.Object.SHA256 = strings.Repeat("a", 64)
	response := request(server.Handler(), "POST", "/v1/evidence/excerpt", token, excerptRequestBody(t))
	if response.Code != 410 {
		t.Fatalf("digest mismatch: got %d: %s", response.Code, response.Body.String())
	}
	if processor.calls != 0 {
		t.Fatal("digest-mismatched source reached transcoder")
	}
}

func TestEvidenceExcerptHandlerRequiresDedicatedScopeAndRejectsUnknownFields(t *testing.T) {
	server, _, tenantID, _, store, _, _ := excerptFixture(t)
	const token = "transcript-only-token"
	sum := sha256.Sum256([]byte(token))
	auth, err := NewStaticTokenAuthenticator([]string{hex.EncodeToString(sum[:]) + ":" + tenantID + ":transcript:read"})
	if err != nil { t.Fatal(err) }
	server.auth = auth
	response := request(server.Handler(), "POST", "/v1/evidence/excerpt", token, excerptRequestBody(t))
	if response.Code != 403 || store.reserveCalls != 0 {
		t.Fatalf("excerpt must require dedicated scope: got %d", response.Code)
	}
}

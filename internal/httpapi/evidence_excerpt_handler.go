package httpapi

import (
	"context"
	"fmt"
	"math"
	"net/http"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"os"
	"strconv"
	"strings"
	"time"
)

var ErrAudioSourceTooLarge = errors.New("audio source exceeds configured limit")

type EvidenceExcerptLimits struct {
	MaxSourceBytes          int64
	MaxOutputBytes          int64
	MaxDurationMS           int64
	MaxPaddingMS            int64
	MaxRequestsPerMinute    int
	MaxConcurrentRequests   int
	ProcessingTimeout       time.Duration
}

type EvidenceExcerptRequest struct {
	EvidenceReference EvidenceReference `json:"evidence_reference"`
	PaddingBeforeMS   int64              `json:"padding_before_ms,omitempty"`
	PaddingAfterMS    int64              `json:"padding_after_ms,omitempty"`
	Format            string             `json:"format,omitempty"`
}

func DefaultEvidenceExcerptLimits() EvidenceExcerptLimits {
	return EvidenceExcerptLimits{
		MaxSourceBytes: 100 << 20, MaxOutputBytes: 1 << 20,
		MaxDurationMS: 15000, MaxPaddingMS: 1000,
		MaxRequestsPerMinute: 20, MaxConcurrentRequests: 1,
		ProcessingTimeout: 60 * time.Second,
	}
}

func EvidenceExcerptLimitsFromEnv() (EvidenceExcerptLimits, error) {
	limits := DefaultEvidenceExcerptLimits()
	var err error
	if limits.MaxSourceBytes, err = excerptInt64Env("VOXPIPE_MAX_EVIDENCE_SOURCE_BYTES", limits.MaxSourceBytes, 1, 512<<20); err != nil { return limits, err }
	if limits.MaxOutputBytes, err = excerptInt64Env("VOXPIPE_MAX_EVIDENCE_EXCERPT_OUTPUT_BYTES", limits.MaxOutputBytes, 1, 10<<20); err != nil { return limits, err }
	if limits.MaxDurationMS, err = excerptInt64Env("VOXPIPE_MAX_EVIDENCE_EXCERPT_DURATION_MS", limits.MaxDurationMS, 1, 60000); err != nil { return limits, err }
	if limits.MaxPaddingMS, err = excerptInt64Env("VOXPIPE_MAX_EVIDENCE_EXCERPT_PADDING_MS", limits.MaxPaddingMS, 0, 5000); err != nil { return limits, err }
	if limits.MaxRequestsPerMinute, err = excerptIntEnv("VOXPIPE_MAX_EVIDENCE_EXCERPT_REQUESTS_PER_MINUTE", limits.MaxRequestsPerMinute, 1, 1000); err != nil { return limits, err }
	if limits.MaxConcurrentRequests, err = excerptIntEnv("VOXPIPE_MAX_CONCURRENT_EVIDENCE_EXCERPTS", limits.MaxConcurrentRequests, 1, 10); err != nil { return limits, err }
	timeoutSeconds, err := excerptIntEnv("VOXPIPE_EVIDENCE_EXCERPT_TIMEOUT_SECONDS", int(limits.ProcessingTimeout.Seconds()), 1, 300)
	if err != nil { return limits, err }
	limits.ProcessingTimeout = time.Duration(timeoutSeconds) * time.Second
	return limits, nil
}

func excerptInt64Env(name string, fallback, minimum, maximum int64) (int64, error) {
	raw := strings.TrimSpace(os.Getenv(name))
	if raw == "" { return fallback, nil }
	value, err := strconv.ParseInt(raw, 10, 64)
	if err != nil || value < minimum || value > maximum { return 0, fmt.Errorf("%s is outside configured bounds", name) }
	return value, nil
}

func excerptIntEnv(name string, fallback, minimum, maximum int) (int, error) {
	raw := strings.TrimSpace(os.Getenv(name))
	if raw == "" { return fallback, nil }
	value, err := strconv.Atoi(raw)
	if err != nil || value < minimum || value > maximum { return 0, fmt.Errorf("%s is outside configured bounds", name) }
	return value, nil
}

func (s *Server) SetEvidenceExcerptDependencies(reader AudioObjectReader, processor AudioExcerptProcessor, limits EvidenceExcerptLimits) error {
	if reader == nil || processor == nil || strings.TrimSpace(reader.Backend()) == "" ||
		limits.MaxSourceBytes < 1 || limits.MaxSourceBytes > 512<<20 ||
		limits.MaxOutputBytes < 1 || limits.MaxOutputBytes > 10<<20 ||
		limits.MaxDurationMS < 1 || limits.MaxDurationMS > 60000 ||
		limits.MaxPaddingMS < 0 || limits.MaxPaddingMS > 5000 ||
		limits.MaxRequestsPerMinute < 1 || limits.MaxRequestsPerMinute > 1000 ||
		limits.MaxConcurrentRequests < 1 || limits.MaxConcurrentRequests > 10 ||
		limits.ProcessingTimeout < time.Second || limits.ProcessingTimeout > 5*time.Minute {
		return fmt.Errorf("evidence excerpt dependencies or limits are invalid")
	}
	s.evidenceExcerptReader = reader
	s.evidenceExcerptProcessor = processor
	s.evidenceExcerptLimits = limits
	s.evidenceExcerptSlots = make(chan struct{}, limits.MaxConcurrentRequests)
	return nil
}

func (s *Server) excerptEvidence(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeEvidenceExcerptRead)
	if !ok { return }
	if s.evidenceExcerptReader == nil || s.evidenceExcerptProcessor == nil || s.evidenceExcerptSlots == nil {
		writeError(w, 503, "EVIDENCE_EXCERPT_NOT_CONFIGURED", "Evidence excerpt delivery is not configured")
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 16*1024)
	decoder := json.NewDecoder(r.Body)
	decoder.DisallowUnknownFields()
	var request EvidenceExcerptRequest
	if err := decoder.Decode(&request); err != nil {
		writeError(w, 400, "INVALID_REQUEST", "Evidence excerpt request is invalid")
		return
	}
	if err := ensureJSONEOF(decoder); err != nil {
		writeError(w, 400, "INVALID_REQUEST", "Request body must contain one JSON object")
		return
	}
	if request.PaddingBeforeMS < 0 || request.PaddingAfterMS < 0 ||
		request.PaddingBeforeMS > s.evidenceExcerptLimits.MaxPaddingMS ||
		request.PaddingAfterMS > s.evidenceExcerptLimits.MaxPaddingMS {
		writeError(w, 400, "INVALID_PADDING", "Excerpt padding is outside configured bounds")
		return
	}
	format := strings.ToLower(strings.TrimSpace(request.Format))
	if format == "" { format = "wav" }
	if format != "wav" && format != "mp3" {
		writeError(w, 415, "EVIDENCE_EXCERPT_FORMAT_UNSUPPORTED", "Requested excerpt format is not supported")
		return
	}
	select {
	case s.evidenceExcerptSlots <- struct{}{}:
		defer func() { <-s.evidenceExcerptSlots }()
	case <-r.Context().Done():
		return
	default:
		w.Header().Set("Retry-After", "1")
		writeError(w, 429, "EVIDENCE_EXCERPT_BUSY", "Evidence excerpt capacity is temporarily exhausted")
		return
	}

	store, ok := s.store.(EvidenceExcerptStore)
	if !ok {
		writeError(w, 503, "EVIDENCE_EXCERPT_NOT_CONFIGURED", "Evidence excerpt storage is not configured")
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), s.evidenceExcerptLimits.ProcessingTimeout)
	defer cancel()
	if err := store.ReserveEvidenceExcerptBudget(ctx, principal.TenantID, s.evidenceExcerptLimits.MaxRequestsPerMinute); err != nil {
		if errors.Is(err, ErrEvidenceExcerptRateLimited) {
			w.Header().Set("Retry-After", "60")
			writeError(w, 429, "EVIDENCE_EXCERPT_RATE_LIMITED", "Tenant evidence excerpt request budget is exhausted")
			return
		}
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt request could not be authorized")
		return
	}
	guard, err := store.AcquireEvidenceReadGuard(ctx, principal.TenantID, request.EvidenceReference)
	if err != nil {
		writeEvidenceExcerptError(w, err)
		return
	}
	defer func() { _ = guard.Close() }()
	if guard.Object.Provider != s.evidenceExcerptReader.Backend() {
		writeError(w, 503, "EVIDENCE_EXCERPT_STORAGE_MISMATCH", "Evidence excerpt storage backend is unavailable")
		return
	}
	if !allowedExcerptCodec(guard.Object.Codec) || !allowedExcerptMIME(guard.Object.MIMEType) {
		writeError(w, 415, "EVIDENCE_EXCERPT_MEDIA_UNSUPPORTED", "Source media codec is not supported for excerpts")
		return
	}
	if _, ok := ffmpegDemuxer(guard.Object.ContainerFormat); !ok {
		writeError(w, 415, "EVIDENCE_EXCERPT_MEDIA_UNSUPPORTED", "Source media container is not supported for excerpts")
		return
	}
	timeRange, ok := guard.Resolution["time_range"].(map[string]any)
	if !ok {
		writeError(w, 410, "EVIDENCE_UNAVAILABLE", "Evidence source is unavailable")
		return
	}
	startMS, startOK := numberInt64(timeRange["start_ms"])
	endMS, endOK := numberInt64(timeRange["end_ms"])
	if !startOK || !endOK || startMS < 0 || endMS <= startMS {
		writeError(w, 410, "EVIDENCE_UNAVAILABLE", "Evidence source is unavailable")
		return
	}
	startMS -= request.PaddingBeforeMS
	if startMS < 0 { startMS = 0 }
	endMS += request.PaddingAfterMS
	if endMS > guard.Object.DurationMS { endMS = guard.Object.DurationMS }
	if endMS <= startMS || endMS-startMS > s.evidenceExcerptLimits.MaxDurationMS {
		writeError(w, 413, "EVIDENCE_EXCERPT_DURATION_LIMIT", "Requested evidence excerpt exceeds the configured duration limit")
		return
	}
	headSize, err := s.evidenceExcerptReader.Head(ctx, guard.Object.ObjectKey)
	if err != nil || headSize != guard.Object.SizeBytes {
		writeError(w, 410, "EVIDENCE_UNAVAILABLE", "Evidence source is unavailable")
		return
	}
	if headSize > s.evidenceExcerptLimits.MaxSourceBytes {
		writeError(w, 413, "EVIDENCE_SOURCE_SIZE_LIMIT", "Source media exceeds the configured read limit")
		return
	}
	if estimatedExcerptBytes(endMS-startMS, format) > s.evidenceExcerptLimits.MaxOutputBytes {
		writeError(w, 413, "EVIDENCE_EXCERPT_OUTPUT_LIMIT", "Requested excerpt cannot fit within the configured output limit")
		return
	}
	inputFile, err := os.CreateTemp(s.evidenceExcerptProcessorTempRoot(), "evidence-input-*.media")
	if err != nil {
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt could not be prepared")
		return
	}
	inputPath := inputFile.Name()
	defer os.Remove(inputPath)
	_ = inputFile.Chmod(0600)
	objectBody, err := s.evidenceExcerptReader.Open(ctx, guard.Object.ObjectKey)
	if err != nil {
		_ = inputFile.Close()
		writeError(w, 410, "EVIDENCE_UNAVAILABLE", "Evidence source is unavailable")
		return
	}
	hasher := sha256.New()
	copied, copyErr := copyEvidenceWithContext(ctx, io.MultiWriter(inputFile, hasher), objectBody, s.evidenceExcerptLimits.MaxSourceBytes)
	closeErr := objectBody.Close()
	syncErr := inputFile.Sync()
	fileCloseErr := inputFile.Close()
	if errors.Is(copyErr, ErrAudioSourceTooLarge) {
		writeError(w, 413, "EVIDENCE_SOURCE_SIZE_LIMIT", "Source media exceeds the configured read limit")
		return
	}
	if copyErr != nil || closeErr != nil || syncErr != nil || fileCloseErr != nil || copied != headSize ||
		!strings.EqualFold(hex.EncodeToString(hasher.Sum(nil)), guard.Object.SHA256) {
		writeError(w, 410, "EVIDENCE_UNAVAILABLE", "Evidence source is unavailable")
		return
	}
	outputSuffix := ".wav"
	if format == "mp3" { outputSuffix = ".mp3" }
	outputFile, err := os.CreateTemp(s.evidenceExcerptProcessorTempRoot(), "evidence-output-*"+outputSuffix)
	if err != nil {
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt could not be prepared")
		return
	}
	outputPath := outputFile.Name()
	_ = outputFile.Close()
	defer os.Remove(outputPath)
	outputSize, err := s.evidenceExcerptProcessor.Extract(ctx, inputPath, outputPath, startMS, endMS,
		guard.Object.AudioTrackIndex, guard.Object.ContainerFormat, format, s.evidenceExcerptLimits.MaxOutputBytes)
	if err != nil {
		if errors.Is(err, ErrAudioExcerptOutputTooLarge) {
			writeError(w, 413, "EVIDENCE_EXCERPT_OUTPUT_LIMIT", "Generated excerpt exceeds the configured output limit")
		} else if errors.Is(err, ErrAudioExcerptFormatUnsupported) {
			writeError(w, 415, "EVIDENCE_EXCERPT_MEDIA_UNSUPPORTED", "Source media format is not supported")
		} else {
			writeError(w, 503, "EVIDENCE_EXCERPT_PROCESSING_FAILED", "Evidence excerpt could not be generated")
		}
		return
	}
	out, err := os.Open(outputPath)
	if err != nil {
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt could not be streamed")
		return
	}
	defer out.Close()
	outInfo, err := out.Stat()
	if err != nil || !outInfo.Mode().IsRegular() || outInfo.Size() != outputSize || outputSize < 1 || outputSize > s.evidenceExcerptLimits.MaxOutputBytes {
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt could not be streamed")
		return
	}
	durationMS := endMS - startMS
	auditDetails := map[string]any{
		"transcript_revision": request.EvidenceReference.TranscriptRevision,
		"format": format,
		"duration_ms": durationMS,
		"output_bytes": outputSize,
		"actor_ref": principal.ActorRef,
	}
	if err := s.store.RecordAuditEvent(ctx, principal.TenantID, guard.SessionID, guard.Object.AssetID,
		"evidence.excerpt.prepared", "authorized", "", auditDetails); err != nil {
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt audit could not be recorded")
		return
	}
	contentType := "audio/wav"
	filename := "evidence-excerpt.wav"
	if format == "mp3" {
		contentType = "audio/mpeg"
		filename = "evidence-excerpt.mp3"
	}
	w.Header().Set("Content-Type", contentType)
	w.Header().Set("Content-Length", strconv.FormatInt(outputSize, 10))
	w.Header().Set("Content-Disposition", `inline; filename="`+filename+`"`)
	w.Header().Set("Cache-Control", "no-store, private")
	w.Header().Set("Pragma", "no-cache")
	w.Header().Set("Vary", "Authorization")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.WriteHeader(200)
	_, streamErr := io.Copy(w, &contextReader{ctx: ctx, reader: out})
	outcome := "succeeded"
	if streamErr != nil { outcome = "interrupted" }
	_ = s.store.RecordAuditEvent(context.Background(), principal.TenantID, guard.SessionID, guard.Object.AssetID,
		"evidence.excerpt.streamed", outcome, "", auditDetails)
}

func (s *Server) evidenceExcerptProcessorTempRoot() string {
	if processor, ok := s.evidenceExcerptProcessor.(*FFmpegExcerptProcessor); ok {
		return processor.tempRoot
	}
	return os.TempDir()
}

func copyEvidenceWithContext(ctx context.Context, dst io.Writer, src io.Reader, maximum int64) (int64, error) {
	limited := io.LimitReader(&contextReader{ctx: ctx, reader: src}, maximum+1)
	written, err := io.Copy(dst, limited)
	if err != nil { return written, err }
	if written > maximum { return written, ErrAudioSourceTooLarge }
	return written, nil
}

func estimatedExcerptBytes(durationMS int64, format string) int64 {
	switch format {
	case "wav":
		return 44 + durationMS*16000*2/1000
	case "mp3":
		return 4096 + durationMS*64000/8000
	default:
		return int64(^uint64(0) >> 1)
	}
}

type contextReader struct {
	ctx context.Context
	reader io.Reader
}

func (r *contextReader) Read(buffer []byte) (int, error) {
	if err := r.ctx.Err(); err != nil { return 0, err }
	return r.reader.Read(buffer)
}

func allowedExcerptCodec(codec string) bool {
	switch strings.ToLower(strings.TrimSpace(codec)) {
	case "aac", "alac", "amr_nb", "amr_wb", "flac", "mp3", "opus", "pcm_alaw",
		"pcm_f32le", "pcm_mulaw", "pcm_s16le", "pcm_s24le", "pcm_s32le", "vorbis":
		return true
	default:
		return false
	}
}

func allowedExcerptMIME(mimeType string) bool {
	mimeType = strings.ToLower(strings.TrimSpace(mimeType))
	return strings.HasPrefix(mimeType, "audio/") || strings.HasPrefix(mimeType, "video/")
}

func writeEvidenceExcerptError(w http.ResponseWriter, err error) {
	switch {
	case errors.Is(err, ErrNotFound):
		writeError(w, 404, "EVIDENCE_NOT_FOUND", "Evidence reference was not found")
	case errors.Is(err, ErrEvidenceInvalid):
		writeError(w, 422, "EVIDENCE_REFERENCE_INVALID", "Evidence reference is invalid")
	case errors.Is(err, ErrEvidenceUnavailable), errors.Is(err, ErrAudioObjectUnavailable), errors.Is(err, ErrAudioObjectKeyInvalid):
		writeError(w, 410, "EVIDENCE_UNAVAILABLE", "Evidence source is unavailable")
	default:
		writeError(w, 500, "INTERNAL_ERROR", "Evidence excerpt request could not be completed")
	}
}

var _ = math.MaxInt64

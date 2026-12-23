package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
)

// ResolveEvidence binds caller-supplied offsets to one immutable transcript
// revision, then re-checks source retention, erasure and legal-hold state in
// the same tenant-scoped transaction before returning a source time range.
func (s *PostgresStore) ResolveEvidence(ctx context.Context, tenantID string, reference EvidenceReference) (map[string]any, error) {
	if !isUUID(tenantID) || !isUUID(reference.TranscriptID) || !isUUID(reference.SegmentID) ||
		reference.TranscriptRevision < 1 || reference.StartChar < 0 || reference.EndChar <= reference.StartChar {
		return nil, ErrEvidenceInvalid
	}
	tenantID = strings.ToLower(tenantID)
	transcriptID := strings.ToLower(reference.TranscriptID)
	segmentID := strings.ToLower(reference.SegmentID)

	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)

	var assetID, language, transcriptText, provider, model, audioSHA256 string
	var modelVersion *string
	var generatedAt time.Time
	var segmentText string
	var segmentStart, segmentEnd int64
	var assetPayload []byte
	err = tx.QueryRow(ctx, `
		SELECT t.asset_id::text, t.language, t.text, t.provider, t.model,
		       t.model_version, t.audio_sha256, t.generated_at,
		       seg.text, seg.start_ms, seg.end_ms, a.payload
		FROM transcripts AS t
		JOIN transcript_segments AS seg
		  ON seg.tenant_id=t.tenant_id
		 AND seg.transcript_id=t.transcript_id
		 AND seg.revision=t.revision
		JOIN audio_assets AS a
		  ON a.tenant_id=t.tenant_id AND a.asset_id=t.asset_id
		WHERE t.tenant_id=$1::uuid AND t.transcript_id=$2::uuid
		  AND t.revision=$3 AND seg.segment_id=$4::uuid
		LIMIT 1
	`, tenantID, transcriptID, reference.TranscriptRevision, segmentID).Scan(
		&assetID, &language, &transcriptText, &provider, &model,
		&modelVersion, &audioSHA256, &generatedAt,
		&segmentText, &segmentStart, &segmentEnd, &assetPayload,
	)
	if errors.Is(err, pgx.ErrNoRows) {
		return nil, ErrNotFound
	}
	if err != nil {
		return nil, err
	}

	var asset map[string]any
	if err := json.Unmarshal(assetPayload, &asset); err != nil {
		return nil, ErrEvidenceUnavailable
	}
	state, _ := asset["state"].(string)
	if state != "accepted" {
		return nil, ErrEvidenceUnavailable
	}
	integrity, _ := asset["integrity"].(map[string]any)
	assetDigest, _ := integrity["digest"].(string)
	if assetDigest == "" || assetDigest != audioSHA256 {
		return nil, ErrEvidenceUnavailable
	}
	media, _ := asset["media"].(map[string]any)
	durationMS, ok := numberInt64(media["duration_ms"])
	if !ok || durationMS < 1 || segmentStart < 0 || segmentEnd <= segmentStart || segmentEnd > durationMS {
		return nil, ErrEvidenceUnavailable
	}
	if expires, exists := asset["retention_expires_at"]; exists {
		expiryText, ok := expires.(string)
		if !ok {
			return nil, ErrEvidenceUnavailable
		}
		expiry, parseErr := time.Parse(time.RFC3339Nano, expiryText)
		if parseErr != nil || !expiry.After(time.Now().UTC()) {
			return nil, ErrEvidenceUnavailable
		}
	}

	var erasurePending bool
	if err := tx.QueryRow(ctx, `
		SELECT EXISTS (
			SELECT 1 FROM ingestion_erasures
			WHERE tenant_id=$1::uuid AND asset_id=$2::uuid
		)
	`, tenantID, assetID).Scan(&erasurePending); err != nil {
		return nil, err
	}
	if erasurePending {
		return nil, ErrEvidenceUnavailable
	}

	var sessionID string
	err = tx.QueryRow(ctx, `
		SELECT session_id::text FROM ingestion_sessions
		WHERE tenant_id=$1::uuid AND payload->>'asset_id'=$2
		ORDER BY updated_at DESC LIMIT 1
	`, tenantID, assetID).Scan(&sessionID)
	if errors.Is(err, pgx.ErrNoRows) || sessionID == "" {
		return nil, ErrEvidenceUnavailable
	}
	if err != nil {
		return nil, err
	}
	hold, err := s.applicableLegalHoldStatus(ctx, tx, tenantID, sessionID, &assetID)
	if err != nil {
		return nil, err
	}
	if holdState, _ := hold["state"].(string); holdState == "active" {
		return nil, ErrEvidenceUnavailable
	}

	segmentRunes := []rune(segmentText)
	if reference.EndChar > len(segmentRunes) {
		return nil, ErrEvidenceInvalid
	}
	quote := string(segmentRunes[reference.StartChar:reference.EndChar])
	if quote != reference.Quote || strings.TrimSpace(quote) == "" {
		return nil, ErrEvidenceInvalid
	}
	startMS, endMS := segmentStart, segmentEnd
	if reference.WordStartIndex != nil {
		rows, queryErr := tx.Query(ctx, `
			SELECT word_index, start_ms, end_ms, text
			FROM transcript_words
			WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid
			  AND revision=$3 AND segment_id=$4::uuid
			  AND word_index >= $5 AND word_index < $6
			ORDER BY word_index
		`, tenantID, transcriptID, reference.TranscriptRevision, segmentID,
			*reference.WordStartIndex, *reference.WordEndIndex)
		if queryErr != nil {
			return nil, queryErr
		}
		words := make([]string, 0, *reference.WordEndIndex-*reference.WordStartIndex)
		expectedIndex := *reference.WordStartIndex
		for rows.Next() {
			var index int
			var wordStart, wordEnd int64
			var wordText string
			if queryErr = rows.Scan(&index, &wordStart, &wordEnd, &wordText); queryErr != nil {
				rows.Close()
				return nil, queryErr
			}
			if index != expectedIndex || wordStart < segmentStart || wordEnd > segmentEnd || wordEnd <= wordStart ||
				!strings.Contains(strings.ToLower(quote), strings.ToLower(wordText)) {
				rows.Close()
				return nil, ErrEvidenceInvalid
			}
			if len(words) == 0 {
				startMS = wordStart
			}
			endMS = wordEnd
			words = append(words, wordText)
			expectedIndex++
		}
		if queryErr = rows.Err(); queryErr != nil {
			rows.Close()
			return nil, queryErr
		}
		rows.Close()
		if len(words) != *reference.WordEndIndex-*reference.WordStartIndex || startMS < segmentStart || endMS > segmentEnd {
			return nil, ErrEvidenceInvalid
		}
	}
	if startMS < 0 || endMS <= startMS || endMS > durationMS {
		return nil, ErrEvidenceInvalid
	}
	if err := tx.Commit(ctx); err != nil {
		return nil, err
	}

	source := map[string]any{
		"asset_id": assetID,
		"audio_sha256": audioSHA256,
		"transcript_id": transcriptID,
		"transcript_revision": reference.TranscriptRevision,
		"language": language,
		"provider": provider,
		"model": model,
		"generated_at": generatedAt.UTC().Format(time.RFC3339Nano),
	}
	if modelVersion != nil {
		source["model_version"] = *modelVersion
	}
	resolvedReference := map[string]any{
		"schema_version": "1.0.0",
		"transcript_id": transcriptID,
		"transcript_revision": reference.TranscriptRevision,
		"segment_id": segmentID,
		"start_char": reference.StartChar,
		"end_char": reference.EndChar,
		"quote": quote,
	}
	if reference.WordStartIndex != nil {
		resolvedReference["word_start_index"] = *reference.WordStartIndex
		resolvedReference["word_end_index"] = *reference.WordEndIndex
	}
	return map[string]any{
		"schema_version": "1.0.0",
		"reference": resolvedReference,
		"source": source,
		"time_range": map[string]any{
			"start_ms": startMS,
			"end_ms": endMS,
			"interval": "half_open",
			"timebase": "milliseconds",
		},
	}, nil
}

var _ EvidenceResolutionStore = (*PostgresStore)(nil)

func evidenceResolutionErrorCode(err error) string {
	switch {
	case errors.Is(err, ErrEvidenceUnavailable):
		return "EVIDENCE_UNAVAILABLE"
	case errors.Is(err, ErrEvidenceInvalid):
		return "EVIDENCE_REFERENCE_INVALID"
	default:
		return fmt.Sprintf("%T", err)
	}
}

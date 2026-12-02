package httpapi

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
)

func (s *PostgresStore) GetTranscriptByAsset(
	ctx context.Context,
	tenantID, assetID string,
	transcriptID *string,
	revision *int,
	limit, offset int,
) (map[string]any, error) {
	if !isUUID(assetID) || !isUUID(tenantID) {
		return nil, fmt.Errorf("tenant and asset identifiers must be UUIDs")
	}
	if (transcriptID == nil) != (revision == nil) {
		return nil, fmt.Errorf("transcript id and revision must be supplied together")
	}
	if transcriptID != nil && !isUUID(*transcriptID) {
		return nil, fmt.Errorf("transcript id must be a UUID")
	}
	if revision != nil && *revision < 1 {
		return nil, fmt.Errorf("transcript revision must be positive")
	}
	if limit < 1 || limit > 100 || offset < 0 || offset > 10000 {
		return nil, fmt.Errorf("transcript result pagination is outside the allowed bounds")
	}

	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback(ctx)

	var selectedTranscriptID, language, text, provider, model, audioSHA256 string
	var selectedRevision int
	var modelVersion *string
	var generatedAt time.Time
	query := `SELECT transcript_id::text,revision,language,text,provider,model,model_version,
		audio_sha256,generated_at
		FROM transcripts
		WHERE tenant_id=$1::uuid AND asset_id=$2::uuid
		ORDER BY created_at DESC,transcript_id DESC,revision DESC LIMIT 1`
	args := []any{tenantID, assetID}
	if transcriptID != nil {
		query = `SELECT transcript_id::text,revision,language,text,provider,model,model_version,
			audio_sha256,generated_at
			FROM transcripts
			WHERE tenant_id=$1::uuid AND asset_id=$2::uuid
				AND transcript_id=$3::uuid AND revision=$4
			LIMIT 1`
		args = append(args, *transcriptID, *revision)
	}
	err = tx.QueryRow(ctx, query, args...).Scan(
		&selectedTranscriptID, &selectedRevision, &language, &text, &provider,
		&model, &modelVersion, &audioSHA256, &generatedAt,
	)
	if err != nil {
		if errors.Is(err, pgx.ErrNoRows) {
			return nil, ErrNotFound
		}
		return nil, err
	}

	var totalSegments int
	if err = tx.QueryRow(ctx, `SELECT count(*) FROM transcript_segments
		WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3`,
		tenantID, selectedTranscriptID, selectedRevision).Scan(&totalSegments); err != nil {
		return nil, err
	}

	speakers := make([]map[string]any, 0)
	speakerRows, err := tx.Query(ctx, `SELECT speaker_id::text,label,confidence
		FROM transcript_speakers
		WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3
		ORDER BY speaker_id LIMIT 101`, tenantID, selectedTranscriptID, selectedRevision)
	if err != nil {
		return nil, err
	}
	for speakerRows.Next() {
		var speakerID string
		var label *string
		var confidence *float64
		if err = speakerRows.Scan(&speakerID, &label, &confidence); err != nil {
			speakerRows.Close()
			return nil, err
		}
		item := map[string]any{"speaker_id": speakerID}
		if label != nil {
			item["label"] = *label
		}
		if confidence != nil {
			item["confidence"] = *confidence
		}
		speakers = append(speakers, item)
	}
	if err = speakerRows.Err(); err != nil {
		speakerRows.Close()
		return nil, err
	}
	speakerRows.Close()
	if len(speakers) > 100 {
		return nil, ErrResultTooLarge
	}

	type segmentRow struct {
		id, text string
		startMS, endMS int64
		confidence *float64
		speakerID *string
	}
	segmentRows, err := tx.Query(ctx, `SELECT segment_id::text,start_ms,end_ms,text,confidence,speaker_id::text
		FROM transcript_segments
		WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3
		ORDER BY start_ms,segment_id LIMIT $4 OFFSET $5`,
		tenantID, selectedTranscriptID, selectedRevision, limit, offset)
	if err != nil {
		return nil, err
	}
	selectedSegments := make([]segmentRow, 0, limit)
	for segmentRows.Next() {
		var segment segmentRow
		if err = segmentRows.Scan(&segment.id, &segment.startMS, &segment.endMS, &segment.text, &segment.confidence, &segment.speakerID); err != nil {
			segmentRows.Close()
			return nil, err
		}
		selectedSegments = append(selectedSegments, segment)
	}
	if err = segmentRows.Err(); err != nil {
		segmentRows.Close()
		return nil, err
	}
	segmentRows.Close()

	segments := make([]map[string]any, 0, len(selectedSegments))
	for _, selected := range selectedSegments {
		segment := map[string]any{
			"segment_id": selected.id,
			"start_ms": selected.startMS,
			"end_ms": selected.endMS,
			"text": selected.text,
			"words": make([]map[string]any, 0),
		}
		if selected.confidence != nil {
			segment["confidence"] = *selected.confidence
		}
		if selected.speakerID != nil {
			segment["speaker_id"] = *selected.speakerID
		}
		wordRows, queryErr := tx.Query(ctx, `SELECT word_index,start_ms,end_ms,text,confidence
			FROM transcript_words
			WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3 AND segment_id=$4::uuid
			ORDER BY word_index LIMIT 1001`, tenantID, selectedTranscriptID, selectedRevision, selected.id)
		if queryErr != nil {
			return nil, queryErr
		}
		words := make([]map[string]any, 0)
		for wordRows.Next() {
			var wordIndex int
			var wordStart, wordEnd int64
			var wordText string
			var wordConfidence *float64
			if queryErr = wordRows.Scan(&wordIndex, &wordStart, &wordEnd, &wordText, &wordConfidence); queryErr != nil {
				wordRows.Close()
				return nil, queryErr
			}
			word := map[string]any{"word_index": wordIndex, "start_ms": wordStart, "end_ms": wordEnd, "text": wordText}
			if wordConfidence != nil {
				word["confidence"] = *wordConfidence
			}
			words = append(words, word)
		}
		if queryErr = wordRows.Err(); queryErr != nil {
			wordRows.Close()
			return nil, queryErr
		}
		wordRows.Close()
		if len(words) > 1000 {
			return nil, ErrResultTooLarge
		}
		segment["words"] = words
		segments = append(segments, segment)
	}
	if err = tx.Commit(ctx); err != nil {
		return nil, err
	}
	result := map[string]any{
		"schema_version": "1.0.0",
		"transcript_id": selectedTranscriptID,
		"revision": selectedRevision,
		"asset_id": assetID,
		"language": language,
		"provider": provider,
		"model": model,
		"audio_sha256": audioSHA256,
		"generated_at": generatedAt.UTC(),
		"speakers": speakers,
		"segments": segments,
		"total_segments": totalSegments,
		"offset": offset,
		"limit": limit,
	}
	if offset == 0 {
		result["text"] = text
	}
	if modelVersion != nil {
		result["model_version"] = *modelVersion
	}
	if offset+len(segments) < totalSegments {
		result["next_offset"] = offset + len(segments)
	}
	return result, nil
}

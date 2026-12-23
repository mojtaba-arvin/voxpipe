package httpapi

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
)

var ErrEvidenceExcerptRateLimited = errors.New("evidence excerpt request budget exceeded")

type EvidenceExcerptStore interface {
	ReserveEvidenceExcerptBudget(context.Context, string, int) error
	AcquireEvidenceReadGuard(context.Context, string, EvidenceReference) (*EvidenceReadGuard, error)
}

type EvidenceAudioObject struct {
	AssetID          string
	Provider         string
	ObjectKey        string
	SHA256           string
	SizeBytes        int64
	DurationMS       int64
	ContainerFormat  string
	Codec            string
	MIMEType         string
	AudioTrackIndex  int
}

// EvidenceReadGuard keeps session-level shared advisory locks on the tenant,
// session and asset until the caller has finished streaming the excerpt.
type EvidenceReadGuard struct {
	conn         *pgxpool.Conn
	tenantKey    string
	sessionKey   string
	assetKey     string
	tenantLocked bool
	sessionLocked bool
	assetLocked  bool
	closed       bool
	SessionID    string
	Resolution   map[string]any
	Object       EvidenceAudioObject
}

func (g *EvidenceReadGuard) Close() error {
	if g == nil || g.closed {
		return nil
	}
	g.closed = true
	if g.conn == nil {
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	var unlockErrors []error
	unlock := func(locked bool, key string) {
		if !locked {
			return
		}
		if _, err := g.conn.Exec(ctx, "SELECT pg_advisory_unlock_shared(hashtextextended($1, 0))", key); err != nil {
			unlockErrors = append(unlockErrors, err)
		}
	}
	unlock(g.assetLocked, g.assetKey)
	unlock(g.sessionLocked, g.sessionKey)
	unlock(g.tenantLocked, g.tenantKey)
	if len(unlockErrors) > 0 {
		raw := g.conn.Hijack()
		_ = raw.Close(ctx)
		g.conn = nil
		return errors.Join(unlockErrors...)
	}
	g.conn.Release()
	g.conn = nil
	return nil
}

func (s *PostgresStore) ReserveEvidenceExcerptBudget(ctx context.Context, tenantID string, maxRequests int) error {
	if !isUUID(tenantID) || maxRequests < 1 || maxRequests > 1000 {
		return ErrEvidenceInvalid
	}
	tenantID = strings.ToLower(tenantID)
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil {
		return err
	}
	defer tx.Rollback(ctx)
	if _, err := tx.Exec(ctx, `DELETE FROM evidence_excerpt_request_buckets
		WHERE tenant_id=$1::uuid AND window_start < now() - interval '24 hours'`, tenantID); err != nil {
		return err
	}
	var count int
	err = tx.QueryRow(ctx, `INSERT INTO evidence_excerpt_request_buckets
		(tenant_id, window_start, request_count)
		VALUES ($1::uuid, date_trunc('minute', now()), 1)
		ON CONFLICT (tenant_id, window_start)
		DO UPDATE SET request_count=evidence_excerpt_request_buckets.request_count+1, updated_at=now()
		WHERE evidence_excerpt_request_buckets.request_count < $2
		RETURNING request_count`, tenantID, maxRequests).Scan(&count)
	if errors.Is(err, pgx.ErrNoRows) {
		return ErrEvidenceExcerptRateLimited
	}
	if err != nil {
		return err
	}
	return tx.Commit(ctx)
}

func (s *PostgresStore) AcquireEvidenceReadGuard(ctx context.Context, tenantID string, reference EvidenceReference) (*EvidenceReadGuard, error) {
	tenantID = strings.ToLower(strings.TrimSpace(tenantID))
	reference.TranscriptID = strings.ToLower(strings.TrimSpace(reference.TranscriptID))
	reference.SegmentID = strings.ToLower(strings.TrimSpace(reference.SegmentID))
	if !isUUID(tenantID) || !isUUID(reference.TranscriptID) || !isUUID(reference.SegmentID) ||
		reference.SchemaVersion != "1.0.0" || reference.TranscriptRevision < 1 ||
		reference.StartChar < 0 || reference.EndChar <= reference.StartChar ||
		reference.EndChar-reference.StartChar > 4096 ||
		len([]rune(reference.Quote)) < 1 || len([]rune(reference.Quote)) > 4096 ||
		(reference.WordStartIndex == nil) != (reference.WordEndIndex == nil) ||
		(reference.WordStartIndex != nil && (*reference.WordStartIndex < 0 || *reference.WordEndIndex <= *reference.WordStartIndex || *reference.WordEndIndex-*reference.WordStartIndex > 1000)) {
		return nil, ErrEvidenceInvalid
	}

	conn, err := s.pool.Acquire(ctx)
	if err != nil {
		return nil, err
	}
	guard := &EvidenceReadGuard{conn: conn, tenantKey: tenantID + ":tenant"}
	fail := func(err error) (*EvidenceReadGuard, error) {
		_ = guard.Close()
		return nil, err
	}
	if _, err := conn.Exec(ctx, "SELECT pg_advisory_lock_shared(hashtextextended($1, 0))", guard.tenantKey); err != nil {
		return fail(err)
	}
	guard.tenantLocked = true

	tx, err := conn.Begin(ctx)
	if err != nil {
		return fail(err)
	}
	if _, err := tx.Exec(ctx, "SELECT set_config('voxpipe.tenant_id', $1, true)", tenantID); err != nil {
		_ = tx.Rollback(ctx)
		return fail(err)
	}
	var assetID string
	err = tx.QueryRow(ctx, `SELECT asset_id::text FROM transcripts
		WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid AND revision=$3
		LIMIT 1`, tenantID, reference.TranscriptID, reference.TranscriptRevision).Scan(&assetID)
	if errors.Is(err, pgx.ErrNoRows) {
		_ = tx.Rollback(ctx)
		return fail(ErrNotFound)
	}
	if err != nil {
		_ = tx.Rollback(ctx)
		return fail(err)
	}
	assetID = strings.ToLower(assetID)
	var sessionID string
	err = tx.QueryRow(ctx, `SELECT session_id::text FROM ingestion_sessions
		WHERE tenant_id=$1::uuid AND payload->>'asset_id'=$2
		ORDER BY updated_at DESC LIMIT 1`, tenantID, assetID).Scan(&sessionID)
	if errors.Is(err, pgx.ErrNoRows) || sessionID == "" || !isUUID(sessionID) || !isUUID(assetID) {
		_ = tx.Rollback(ctx)
		return fail(ErrEvidenceUnavailable)
	}
	if err != nil {
		_ = tx.Rollback(ctx)
		return fail(err)
	}
	if err := tx.Commit(ctx); err != nil {
		return fail(err)
	}
	sessionID = strings.ToLower(sessionID)
	guard.SessionID = sessionID
	guard.sessionKey = tenantID + ":session:" + sessionID
	guard.assetKey = tenantID + ":asset:" + assetID
	if _, err := conn.Exec(ctx, "SELECT pg_advisory_lock_shared(hashtextextended($1, 0))", guard.sessionKey); err != nil {
		return fail(err)
	}
	guard.sessionLocked = true
	if _, err := conn.Exec(ctx, "SELECT pg_advisory_lock_shared(hashtextextended($1, 0))", guard.assetKey); err != nil {
		return fail(err)
	}
	guard.assetLocked = true

	resolution, err := s.ResolveEvidence(ctx, tenantID, reference)
	if err != nil {
		return fail(err)
	}
	source, ok := resolution["source"].(map[string]any)
	if !ok {
		return fail(ErrEvidenceUnavailable)
	}
	resolvedAssetID, _ := source["asset_id"].(string)
	if strings.ToLower(resolvedAssetID) != assetID {
		return fail(ErrEvidenceUnavailable)
	}

	assetTx, err := conn.Begin(ctx)
	if err != nil {
		return fail(err)
	}
	if _, err := assetTx.Exec(ctx, "SELECT set_config('voxpipe.tenant_id', $1, true)", tenantID); err != nil {
		_ = assetTx.Rollback(ctx)
		return fail(err)
	}
	var assetPayload []byte
	err = assetTx.QueryRow(ctx, `SELECT payload FROM audio_assets
		WHERE tenant_id=$1::uuid AND asset_id=$2::uuid FOR SHARE`, tenantID, assetID).Scan(&assetPayload)
	if errors.Is(err, pgx.ErrNoRows) {
		_ = assetTx.Rollback(ctx)
		return fail(ErrEvidenceUnavailable)
	}
	if err != nil {
		_ = assetTx.Rollback(ctx)
		return fail(err)
	}
	if err := assetTx.Commit(ctx); err != nil {
		return fail(err)
	}
	var asset map[string]any
	if err := json.Unmarshal(assetPayload, &asset); err != nil {
		return fail(ErrEvidenceUnavailable)
	}
	object, err := evidenceAudioObjectFromPayload(asset, tenantID, assetID, source)
	if err != nil {
		return fail(err)
	}
	guard.Resolution = resolution
	guard.Object = object
	return guard, nil
}

func evidenceAudioObjectFromPayload(asset map[string]any, tenantID, assetID string, source map[string]any) (EvidenceAudioObject, error) {
	if state, _ := asset["state"].(string); state != "accepted" {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	integrity, _ := asset["integrity"].(map[string]any)
	digest, _ := integrity["digest"].(string)
	if len(digest) != 64 {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	if _, err := hex.DecodeString(digest); err != nil {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	audioSHA, _ := source["audio_sha256"].(string)
	if !strings.EqualFold(digest, audioSHA) {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	media, _ := asset["media"].(map[string]any)
	sizeBytes, sizeOK := numberInt64(media["size_bytes"])
	durationMS, durationOK := numberInt64(media["duration_ms"])
	if !sizeOK || sizeBytes < 1 {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	codec, _ := media["codec"].(string)
	container, _ := media["container_format"].(string)
	mimeType, _ := media["mime_type"].(string)
	trackIndex := 0
	if rawIndex := media["audio_track_index"]; rawIndex != nil {
		index, ok := numberInt64(rawIndex)
		if !ok || index < 0 || index > 31 {
			return EvidenceAudioObject{}, ErrEvidenceUnavailable
		}
		trackIndex = int(index)
	}
	if !durationOK || durationMS < 1 || codec == "" || container == "" || mimeType == "" {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	storage, _ := asset["storage"].(map[string]any)
	provider, _ := storage["provider"].(string)
	objectKey, _ := storage["object_key"].(string)
	expectedKey := fmt.Sprintf("tenant/%s/assets/%s/source", tenantID, assetID)
	if objectKey != expectedKey || (provider != "local" && provider != "s3_compatible") {
		return EvidenceAudioObject{}, ErrEvidenceUnavailable
	}
	return EvidenceAudioObject{
		AssetID: assetID, Provider: provider, ObjectKey: objectKey,
		SHA256: strings.ToLower(digest), SizeBytes: sizeBytes, DurationMS: durationMS,
		ContainerFormat: strings.ToLower(container), Codec: strings.ToLower(codec),
		MIMEType: strings.ToLower(mimeType), AudioTrackIndex: trackIndex,
	}, nil
}

var _ EvidenceExcerptStore = (*PostgresStore)(nil)

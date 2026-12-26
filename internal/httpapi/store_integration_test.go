package httpapi

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"
)

func TestPostgresStoreEnforcesTenantStagingAndRateQuotas(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	makeSession := func(tenantID, key string, size int64) map[string]any {
		id, _ := newUUID()
		now := time.Now().UTC().Format(time.RFC3339Nano)
		return map[string]any{
			"session_id": id, "tenant_id": tenantID, "idempotency_key": key,
			"state": "created", "staging_reference": tenantID + "/" + id + "/source",
			"upload": map[string]any{"expected_size_bytes": size, "received_size_bytes": int64(0), "expected_sha256": strings.Repeat("a", 64)},
			"created_at": now, "updated_at": now,
			"expires_at": time.Now().UTC().Add(time.Hour).Format(time.RFC3339Nano),
		}
	}
	tenant, _ := newUUID()
	limits := TenantLimits{MaxConcurrentUploads: 2, MaxStagedBytes: 20, MaxIngestionsPerMinute: 10}
	first := makeSession(tenant, "quota-staged-first-0001", 12)
	if _, _, err := store.CreateSession(ctx, tenant, first["idempotency_key"].(string), first, limits); err != nil {
		t.Fatalf("first reservation should fit: %v", err)
	}
	second := makeSession(tenant, "quota-staged-second-0001", 12)
	if _, _, err := store.CreateSession(ctx, tenant, second["idempotency_key"].(string), second, limits); err != ErrQuotaExceeded {
		t.Fatalf("second reservation must exceed staged-byte quota, got %v", err)
	}

	uploadTenant, _ := newUUID()
	uploadLimits := TenantLimits{MaxConcurrentUploads: 1, MaxStagedBytes: 100, MaxIngestionsPerMinute: 10}
	uploadA := makeSession(uploadTenant, "quota-concurrent-first-0001", 1)
	uploadB := makeSession(uploadTenant, "quota-concurrent-second-0001", 1)
	for _, candidate := range []map[string]any{uploadA, uploadB} {
		if _, _, err := store.CreateSession(ctx, uploadTenant, candidate["idempotency_key"].(string), candidate, uploadLimits); err != nil {
			t.Fatalf("create upload reservation: %v", err)
		}
		updated := cloneMap(candidate)
		updated["state"] = "receiving"
		updated["updated_at"] = time.Now().UTC().Format(time.RFC3339Nano)
		if err := store.UpdateSession(ctx, uploadTenant, candidate["session_id"].(string), "created", updated); err != nil {
			t.Fatalf("mark upload receiving: %v", err)
		}
	}
	owner, _ := newUUID()
	if err := store.BeginUpload(ctx, uploadTenant, uploadA["session_id"].(string), owner, 30, 1); err != nil {
		t.Fatalf("first upload should be admitted: %v", err)
	}
	ownerB, _ := newUUID()
	if err := store.BeginUpload(ctx, uploadTenant, uploadB["session_id"].(string), ownerB, 30, 1); err != ErrQuotaExceeded {
		t.Fatalf("second upload must exceed concurrent quota, got %v", err)
	}
	if err := store.EndUpload(ctx, uploadTenant, uploadA["session_id"].(string), owner, "succeeded", ""); err != nil {
		t.Fatal(err)
	}

	rateTenant, _ := newUUID()
	rateLimits := TenantLimits{MaxConcurrentUploads: 2, MaxStagedBytes: 1024, MaxIngestionsPerMinute: 1}
	rateFirst := makeSession(rateTenant, "quota-rate-first-0001", 1)
	if _, _, err := store.CreateSession(ctx, rateTenant, rateFirst["idempotency_key"].(string), rateFirst, rateLimits); err != nil {
		t.Fatalf("first ingestion should pass rate limit: %v", err)
	}
	rateSecond := makeSession(rateTenant, "quota-rate-second-0001", 1)
	if _, _, err := store.CreateSession(ctx, rateTenant, rateSecond["idempotency_key"].(string), rateSecond, rateLimits); err != ErrRateLimited {
		t.Fatalf("second ingestion must be rate limited, got %v", err)
	}
}



func TestPostgresStoreResolvesImmutableEvidenceWithinTenantAndErasureBoundary(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenant, _ := newUUID()
	assetID, _ := newUUID()
	sessionID, _ := newUUID()
	transcriptID, _ := newUUID()
	segmentID, _ := newUUID()
	nonMonotonicSegmentID, _ := newUUID()
	now := time.Now().UTC()
	digest := strings.Repeat("a", 64)
	asset := map[string]any{
		"schema_version": "1.0.0",
		"asset_id": assetID,
		"tenant_id": tenantID,
		"source": map[string]any{"kind": "file_upload"},
		"media": map[string]any{
			"mime_type": "audio/wav", "container_format": "wav", "codec": "pcm_s16le", "duration_ms": 1000,
			"size_bytes": 100, "sample_rate_hz": 16000, "channels": 1,
		},
		"integrity": map[string]any{"algorithm": "sha256", "digest": digest},
		"storage": map[string]any{"provider": "local", "object_key": "tenant/" + tenantID + "/assets/" + assetID + "/source"},
		"state": "accepted",
		"created_at": now.Format(time.RFC3339Nano),
		"updated_at": now.Format(time.RFC3339Nano),
	}
	assetJSON, err := json.Marshal(asset)
	if err != nil {
		t.Fatal(err)
	}
	sessionJSON, err := json.Marshal(map[string]any{"session_id": sessionID, "asset_id": assetID, "tenant_id": tenantID})
	if err != nil {
		t.Fatal(err)
	}
	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	_, err = tx.Exec(ctx, "INSERT INTO audio_assets (asset_id, tenant_id, payload, updated_at) VALUES ($1,$2,$3::jsonb,$4)",
		assetID, tenantID, assetJSON, now)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO ingestion_sessions (session_id, tenant_id, idempotency_key, state, payload, updated_at) VALUES ($1,$2,$3,'completed',$4::jsonb,$5)",
		sessionID, tenantID, "evidence-resolution-test-0001", sessionJSON, now)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcripts
		(tenant_id, transcript_id, asset_id, revision, language, text, provider, model, audio_sha256, generated_at)
		VALUES ($1,$2,$3,1,'fa-IR','سلام جلسه','local','fixture',$4,$5)`,
		tenantID, transcriptID, assetID, digest, now)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_segments
		(tenant_id,transcript_id,revision,segment_id,start_ms,end_ms,text)
		VALUES ($1,$2,1,$3,100,900,'سلام جلسه')`,
		tenantID, transcriptID, segmentID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_words
		(tenant_id,transcript_id,revision,segment_id,word_index,start_ms,end_ms,text)
		VALUES ($1,$2,1,$3,0,100,500,'سلام'),($1,$2,1,$3,1,500,900,'جلسه')`,
		tenantID, transcriptID, segmentID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_segments
		(tenant_id,transcript_id,revision,segment_id,start_ms,end_ms,text)
		VALUES ($1,$2,1,$3,100,900,'سلام جلسه')`,
		tenantID, transcriptID, nonMonotonicSegmentID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_words
		(tenant_id,transcript_id,revision,segment_id,word_index,start_ms,end_ms,text)
		VALUES ($1,$2,1,$3,0,100,500,'سلام'),($1,$2,1,$3,1,200,300,'جلسه')`,
		tenantID, transcriptID, nonMonotonicSegmentID)
	if err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	reference := EvidenceReference{
		SchemaVersion: "1.0.0", TranscriptID: transcriptID, TranscriptRevision: 1,
		SegmentID: segmentID, StartChar: 0, EndChar: 4, Quote: "سلام",
		WordStartIndex: intPointer(0), WordEndIndex: intPointer(1),
	}
	resolved, err := store.ResolveEvidence(ctx, tenantID, reference)
	if err != nil {
		t.Fatalf("resolve exact tenant evidence: %v", err)
	}
	timeRange := resolved["time_range"].(map[string]any)
	if timeRange["start_ms"] != int64(100) || timeRange["end_ms"] != int64(500) {
		t.Fatalf("unexpected word time range: %#v", timeRange)
	}

	// Simulate the retention/erasure worker's session-level advisory guard.
	// Resolution must wait for both the session and asset deletion locks.
	guardConn, err := store.pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	tenantLockKey := tenantID + ":tenant"
	sessionLockKey := tenantID + ":session:" + sessionID
	assetLockKey := tenantID + ":asset:" + assetID
	tenantLockHeld, sessionLockHeld, assetLockHeld := false, false, false
	defer func() {
		if assetLockHeld {
			_, _ = guardConn.Exec(context.Background(), "SELECT pg_advisory_unlock(hashtextextended($1, 0))", assetLockKey)
		}
		if sessionLockHeld {
			_, _ = guardConn.Exec(context.Background(), "SELECT pg_advisory_unlock(hashtextextended($1, 0))", sessionLockKey)
		}
		if tenantLockHeld {
			_, _ = guardConn.Exec(context.Background(), "SELECT pg_advisory_unlock_shared(hashtextextended($1, 0))", tenantLockKey)
		}
		guardConn.Release()
	}()
	if _, err := guardConn.Exec(ctx, "SELECT pg_advisory_lock_shared(hashtextextended($1, 0))", tenantLockKey); err != nil {
		t.Fatal(err)
	}
	tenantLockHeld = true
	if _, err := guardConn.Exec(ctx, "SELECT pg_advisory_lock(hashtextextended($1, 0))", sessionLockKey); err != nil {
		t.Fatal(err)
	}
	sessionLockHeld = true
	if _, err := guardConn.Exec(ctx, "SELECT pg_advisory_lock(hashtextextended($1, 0))", assetLockKey); err != nil {
		t.Fatal(err)
	}
	assetLockHeld = true

	guardResolveCtx, guardResolveCancel := context.WithTimeout(ctx, 5*time.Second)
	defer guardResolveCancel()
	guardResolveDone := make(chan error, 1)
	go func() {
		_, resolveErr := store.ResolveEvidence(guardResolveCtx, tenantID, reference)
		guardResolveDone <- resolveErr
	}()
	select {
	case resolveErr := <-guardResolveDone:
		t.Fatalf("evidence resolution completed while the erasure session lock was held: %v", resolveErr)
	case <-time.After(200 * time.Millisecond):
	}
	if _, err := guardConn.Exec(ctx, "SELECT pg_advisory_unlock(hashtextextended($1, 0))", sessionLockKey); err != nil {
		t.Fatal(err)
	}
	sessionLockHeld = false
	select {
	case resolveErr := <-guardResolveDone:
		t.Fatalf("evidence resolution completed while the erasure asset lock was held: %v", resolveErr)
	case <-time.After(200 * time.Millisecond):
	}
	if _, err := guardConn.Exec(ctx, "SELECT pg_advisory_unlock(hashtextextended($1, 0))", assetLockKey); err != nil {
		t.Fatal(err)
	}
	assetLockHeld = false
	if _, err := guardConn.Exec(ctx, "SELECT pg_advisory_unlock_shared(hashtextextended($1, 0))", tenantLockKey); err != nil {
		t.Fatal(err)
	}
	tenantLockHeld = false
	select {
	case resolveErr := <-guardResolveDone:
		if resolveErr != nil {
			t.Fatalf("evidence resolution should resume after the erasure guard releases: %v", resolveErr)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("evidence resolution did not resume after the erasure guard released")
	}

	fullSegmentReference := EvidenceReference{
		SchemaVersion: "1.0.0", TranscriptID: transcriptID, TranscriptRevision: 1,
		SegmentID: segmentID, StartChar: 0, EndChar: 9, Quote: "سلام جلسه",
		WordStartIndex: intPointer(0), WordEndIndex: intPointer(2),
	}
	mismatchedWordSpan := fullSegmentReference
	mismatchedWordSpan.WordStartIndex = intPointer(1)
	if _, err := store.ResolveEvidence(ctx, tenantID, mismatchedWordSpan); err != ErrEvidenceInvalid {
		t.Fatalf("word indexes that cover only part of the quoted span must be rejected: %v", err)
	}
	fullSegmentResolved, err := store.ResolveEvidence(ctx, tenantID, fullSegmentReference)
	if err != nil {
		t.Fatalf("resolve exact full-segment word span: %v", err)
	}
	fullSegmentTime := fullSegmentResolved["time_range"].(map[string]any)
	if fullSegmentTime["start_ms"] != int64(100) || fullSegmentTime["end_ms"] != int64(900) {
		t.Fatalf("unexpected full-segment word time range: %#v", fullSegmentTime)
	}

	nonMonotonicReference := fullSegmentReference
	nonMonotonicReference.SegmentID = nonMonotonicSegmentID
	if _, err := store.ResolveEvidence(ctx, tenantID, nonMonotonicReference); err != ErrEvidenceInvalid {
		t.Fatalf("non-monotonic word timings must be rejected: %v", err)
	}

	holdID, _ := newUUID()
	_, err = store.CreateLegalHold(ctx, tenantID, holdID, strings.Repeat("a", 64), LegalHoldInput{
		ScopeType: "asset", ScopeID: assetID,
		DataCategories: []string{"audio_transcript_content"},
		ReasonReference: "evidence-resolution-active-hold",
		ReviewAfter: now.Add(24 * time.Hour),
	})
	if err != nil {
		t.Fatalf("create active legal hold fixture: %v", err)
	}
	if _, err := store.ResolveEvidence(ctx, tenantID, reference); err != nil {
		t.Fatalf("active legal hold must preserve data without denying an authorized read: %v", err)
	}
	if _, err := store.ResolveEvidence(ctx, otherTenant, reference); err != ErrNotFound {
		t.Fatalf("cross-tenant reference must be indistinguishable from missing: %v", err)
	}
	stale := reference
	stale.TranscriptRevision = 2
	if _, err := store.ResolveEvidence(ctx, tenantID, stale); err != ErrNotFound {
		t.Fatalf("stale revision must not resolve: %v", err)
	}

	digestTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = digestTx.Exec(ctx, "UPDATE audio_assets SET payload=jsonb_set(payload, '{integrity,digest}', to_jsonb($3::text), true), updated_at=$4 WHERE tenant_id=$1::uuid AND asset_id=$2::uuid", tenantID, assetID, strings.Repeat("b", 64), now)
	if err != nil {
		digestTx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := digestTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := store.ResolveEvidence(ctx, tenantID, reference); err != ErrEvidenceUnavailable {
		t.Fatalf("asset digest mismatch must make the source unavailable: %v", err)
	}
	restoreDigestTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = restoreDigestTx.Exec(ctx, "UPDATE audio_assets SET payload=$3::jsonb, updated_at=$4 WHERE tenant_id=$1::uuid AND asset_id=$2::uuid", tenantID, assetID, assetJSON, now)
	if err != nil {
		restoreDigestTx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := restoreDigestTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	expiredAsset := make(map[string]any, len(asset)+1)
	for key, value := range asset {
		expiredAsset[key] = value
	}
	expiredAsset["retention_expires_at"] = now.Add(-time.Minute).Format(time.RFC3339Nano)
	expiredJSON, err := json.Marshal(expiredAsset)
	if err != nil {
		t.Fatal(err)
	}
	expiryTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = expiryTx.Exec(ctx, "UPDATE audio_assets SET payload=$3::jsonb, updated_at=$4 WHERE tenant_id=$1::uuid AND asset_id=$2::uuid",
		tenantID, assetID, expiredJSON, now)
	if err != nil {
		expiryTx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := expiryTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := store.ResolveEvidence(ctx, tenantID, reference); err != ErrEvidenceUnavailable {
		t.Fatalf("expired source must be unavailable: %v", err)
	}
	restoreTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = restoreTx.Exec(ctx, "UPDATE audio_assets SET payload=$3::jsonb, updated_at=$4 WHERE tenant_id=$1::uuid AND asset_id=$2::uuid",
		tenantID, assetID, assetJSON, now)
	if err != nil {
		restoreTx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := restoreTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	erasureID, _ := newUUID()
	erasureTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = erasureTx.Exec(ctx, `INSERT INTO ingestion_erasures
		(erasure_id, tenant_id, session_id, asset_id, idempotency_key, state, requested_at, updated_at, available_at)
		VALUES ($1,$2,$3,$4,'evidence-resolution-erasure-0001','accepted',now(),now(),now())`,
		erasureID, tenantID, sessionID, assetID)
	if err != nil {
		erasureTx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := erasureTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if _, err := store.ResolveEvidence(ctx, tenantID, reference); err != ErrEvidenceUnavailable {
		t.Fatalf("pending erasure must make source unavailable: %v", err)
	}
}

func TestPostgresStoreSearchesTranscriptSegmentsWithinTenant(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenant, _ := newUUID()
	assetID, _ := newUUID()
	transcriptID, _ := newUUID()
	segmentID, _ := newUUID()
	speakerID, _ := newUUID()
	now := time.Now().UTC()
	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO audio_assets (asset_id, tenant_id, payload, updated_at) VALUES ($1,$2,$3::jsonb,$4)",
		assetID, tenantID, `{"asset_id":"`+assetID+`","source":{"kind":"test"}}`, now)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcripts
		(tenant_id, transcript_id, asset_id, revision, language, text, provider, model, audio_sha256, generated_at)
		VALUES ($1,$2,$3,1,'fa','جلسه فروش فردا','faster-whisper','small',$4,$5)`,
		tenantID, transcriptID, assetID, strings.Repeat("a", 64), now)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO transcript_speakers (tenant_id,transcript_id,revision,speaker_id,label) VALUES ($1,$2,1,$3,'speaker_1')",
		tenantID, transcriptID, speakerID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_segments
		(tenant_id,transcript_id,revision,segment_id,start_ms,end_ms,text,speaker_id)
		VALUES ($1,$2,1,$3,1200,2400,'جلسه فروش فردا',$4)`,
		tenantID, transcriptID, segmentID, speakerID)
	if err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	items, err := store.SearchTranscriptSegments(ctx, tenantID, "جلسه فروش", TranscriptSearchFilters{
		AssetID: &assetID, Language: stringPointer("fa"), SpeakerID: &speakerID,
		StartMS: int64Pointer(1000), EndMS: int64Pointer(3000),
	}, 10, 0)
	if err != nil {
		t.Fatal(err)
	}
	if len(items) != 1 || items[0]["transcript_id"] != transcriptID || items[0]["text"] != "جلسه فروش فردا" {
		t.Fatalf("unexpected transcript search result: %#v", items)
	}
	crossTenant, err := store.SearchTranscriptSegments(ctx, otherTenant, "جلسه فروش", TranscriptSearchFilters{}, 10, 0)
	if err != nil || len(crossTenant) != 0 {
		t.Fatalf("cross-tenant search must return no rows: %#v %v", crossTenant, err)
	}
	filtered, err := store.SearchTranscriptSegments(ctx, tenantID, "جلسه فروش", TranscriptSearchFilters{Revision: intPointer(2)}, 10, 0)
	if err != nil || len(filtered) != 0 {
		t.Fatalf("revision filter should exclude other revisions: %#v %v", filtered, err)
	}
}

func stringPointer(value string) *string { return &value }
func intPointer(value int) *int { return &value }
func int64Pointer(value int64) *int64 { return &value }

func TestPostgresStoreUploadLifecycle(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, err := newUUID(); if err != nil { t.Fatal(err) }
	sessionID, err := newUUID(); if err != nil { t.Fatal(err) }
	assetID, err := newUUID(); if err != nil { t.Fatal(err) }
	jobID, err := newUUID(); if err != nil { t.Fatal(err) }
	now := time.Now().UTC().Format(time.RFC3339Nano)
	session := map[string]any{
		"schema_version":"1.0.0",
		"session_id":sessionID,
		"tenant_id":tenantID,
		"mode":"batch",
		"source":map[string]any{"kind":"file_upload"},
		"state":"created",
		"idempotency_key":"go-store-integration-test-0001",
		"asset_id":assetID,
		"staging_reference":tenantID+"/"+sessionID+"/source",
		"upload":map[string]any{
			"expected_size_bytes":int64(12),
			"received_size_bytes":int64(12),
			"expected_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
		},
		"created_at":now,
		"updated_at":now,
		"expires_at":time.Now().UTC().Add(time.Hour).Format(time.RFC3339Nano),
	}
	created, inserted, err := store.CreateSession(ctx,tenantID,session["idempotency_key"].(string),session,TenantLimits{})
	if err != nil {
		t.Fatal(err)
	}
	if !inserted || created["session_id"]!=sessionID {
		t.Fatalf("unexpected create result: %#v",created)
	}
	duplicate, wasInserted, err := store.CreateSession(ctx, tenantID, session["idempotency_key"].(string), session, TenantLimits{})
	if err != nil || wasInserted || duplicate["session_id"] != sessionID {
		t.Fatalf("idempotent create failed: inserted=%v duplicate=%#v err=%v", wasInserted, duplicate, err)
	}
	otherTenant, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.GetSession(ctx, otherTenant, sessionID); err != ErrNotFound {
		t.Fatalf("cross-tenant session lookup should be hidden, got %v", err)
	}
	receiving := cloneMap(created)
	receiving["state"]="receiving"
	receiving["updated_at"]=time.Now().UTC().Format(time.RFC3339Nano)
	if err:=store.UpdateSession(ctx,tenantID,sessionID,"created",receiving); err!=nil {
		t.Fatal(err)
	}
	ownerID, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	if err := store.BeginUpload(ctx, tenantID, sessionID, ownerID, 30, 1); err != nil {
		t.Fatal(err)
	}
	if err := store.BeginUpload(ctx, tenantID, sessionID, "33333333-3333-4333-8333-333333333333", 30, 1); err != ErrConflict {
		t.Fatalf("concurrent upload lease should conflict, got %v", err)
	}
	finalizing:=cloneMap(receiving)
	finalizing["state"]="finalizing"
	finalizing["updated_at"]=time.Now().UTC().Format(time.RFC3339Nano)
	if _,err:=store.FinalizeSession(ctx,tenantID,sessionID,jobID,3,finalizing); err!=ErrConflict {
		t.Fatalf("finalization must be fenced by active upload lease, got %v",err)
	}
	if err := store.EndUpload(ctx, tenantID, sessionID, ownerID, "succeeded", ""); err != nil {
		t.Fatal(err)
	}
	job,err:=store.FinalizeSession(ctx,tenantID,sessionID,jobID,3,finalizing)
	if err!=nil {
		t.Fatal(err)
	}
	if job["state"]!="pending" {
		t.Fatalf("expected pending job: %#v",job)
	}
	if err := store.RecordAuditEvent(ctx, tenantID, sessionID, "", "test.event", "succeeded", "", map[string]any{"source":"test"}); err != nil { t.Fatal(err) }
	missingAssetID, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	if _, err := store.GetAsset(ctx, tenantID, missingAssetID); err != ErrNotFound {
		t.Fatalf("missing asset lookup should be tenant-scoped not-found, got %v", err)
	}
	matches, err := store.SearchAssets(ctx, tenantID, "wav", 5)
	if err != nil || len(matches) != 0 {
		t.Fatalf("empty tenant metadata search should return no results: %#v %v", matches, err)
	}
	otherMatches, err := store.SearchAssets(ctx, otherTenant, "wav", 5)
	if err != nil || len(otherMatches) != 0 {
		t.Fatalf("cross-tenant metadata search should return no results: %#v %v", otherMatches, err)
	}
	status,storedJob,err:=store.GetStatus(ctx,tenantID,sessionID)
	if err!=nil {
		t.Fatal(err)
	}
	if status["state"]!="finalizing" || storedJob["job_id"]!=jobID {
		t.Fatalf("unexpected status: %#v %#v",status,storedJob)
	}
	if priorState,err:=store.Cancel(ctx,tenantID,sessionID); err!=nil || priorState!="finalizing" {
		t.Fatalf("cancel failed: prior_state=%q err=%v",priorState,err)
	}
	cancelled,err:=store.GetSession(ctx,tenantID,sessionID)
	if err!=nil || cancelled["state"]!="cancelled" {
		t.Fatalf("session was not cancelled: %#v %v",cancelled,err)
	}
}


func TestPostgresStoreOperationalSummaryIsTenantScopedAndAggregateOnly(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	tenant, err := newUUID(); if err != nil { t.Fatal(err) }
	otherTenant, err := newUUID(); if err != nil { t.Fatal(err) }

	insert := func(tenantID, state string, attempts int, lastError string, lease bool, started bool) {
		t.Helper()
		sessionID, err := newUUID(); if err != nil { t.Fatal(err) }
		jobID, err := newUUID(); if err != nil { t.Fatal(err) }
		tx, err := store.beginTenant(ctx, tenantID); if err != nil { t.Fatal(err) }
		defer tx.Rollback(ctx)
		_, err = tx.Exec(ctx, "INSERT INTO ingestion_sessions (session_id,tenant_id,idempotency_key,state,payload,updated_at) VALUES ($1::uuid,$2::uuid,$3,$4,'{}'::jsonb,now()-interval '1 hour')",
			sessionID,tenantID,"ops-summary-"+jobID,"queued")
		if err != nil {
			t.Fatal(err)
		}
		var leaseOwner any
		var leaseExpiry any
		if lease {
			owner, err := newUUID(); if err != nil { t.Fatal(err) }
			leaseOwner, leaseExpiry = owner, time.Now().UTC().Add(time.Hour)
		}
		var startedAt any
		if started {
			startedAt = time.Now().UTC().Add(-10*time.Minute)
		}
		_, err = tx.Exec(ctx, "INSERT INTO ingestion_jobs (job_id,tenant_id,session_id,state,attempts,max_attempts,lease_owner,lease_expires_at,last_error_code,started_at,created_at,updated_at) VALUES ($1::uuid,$2::uuid,$3::uuid,$4,$5,5,$6,$7,$8,$9,now()-interval '2 hours',now()-interval '5 minutes')",
			jobID,tenantID,sessionID,state,attempts,leaseOwner,leaseExpiry,nullIfEmpty(lastError),startedAt)
		if err != nil {
			t.Fatal(err)
		}
		if err := tx.Commit(ctx); err != nil {
			t.Fatal(err)
		}
	}
	insert(tenant,"pending",0,"",false,false)
	insert(tenant,"leased",1,"",true,true)
	insert(tenant,"completed",2,"",false,true)
	insert(tenant,"dead",3,"STT_FAILED",false,true)
	insert(otherTenant,"pending",0,"",false,false)

	insertWorker := func(tenantID, state, heartbeatAge, jobAge string) string {
		t.Helper()
		workerID, err := newUUID(); if err != nil { t.Fatal(err) }
		tx, err := store.beginTenant(ctx, tenantID); if err != nil { t.Fatal(err) }
		defer tx.Rollback(ctx)
		statement := "INSERT INTO ingestion_worker_heartbeats (tenant_id,worker_id,state,started_at,heartbeat_at,last_job_started_at,stopped_at,updated_at) VALUES ($1::uuid,$2::uuid,$3,now()-interval '1 hour',now()-$4::interval,CASE WHEN $5::boolean THEN now()-$6::interval ELSE NULL END,CASE WHEN $3='stopped' THEN now() ELSE NULL END,now())"
		jobAgeValue := jobAge
		if jobAgeValue == "" {
			jobAgeValue = "0 seconds"
		}
		_, err = tx.Exec(ctx, statement, tenantID, workerID, state, heartbeatAge, jobAge != "", jobAgeValue)
		if err != nil {
			t.Fatal(err)
		}
		if err := tx.Commit(ctx); err != nil {
			t.Fatal(err)
		}
		return workerID
	}
	workerIdleID := insertWorker(tenant,"idle","0 seconds","")
	workerBusyID := insertWorker(tenant,"busy","0 seconds","15 seconds")
	workerStaleBusyID := insertWorker(tenant,"busy","2 minutes","3 minutes")
	insertWorker(tenant,"stopped","0 seconds","")
	insertWorker(otherTenant,"idle","0 seconds","")

	summary, err := store.GetOperationalSummary(ctx,tenant,24)
	if err != nil {
		t.Fatal(err)
	}
	ingestions := summary["ingestions"].(map[string]any)
	jobs := summary["jobs"].(map[string]any)
	queue := summary["queue"].(map[string]any)
	workers := summary["workers"].(map[string]any)
	if ingestions["total"] != int64(4) || jobs["total"] != int64(4) {
		t.Fatalf("summary must include only four rows from the authenticated tenant: %#v",summary)
	}
	if jobs["retry_count"] != int64(3) || jobs["processing_failure_count"] != int64(1) {
		t.Fatalf("retry/failure aggregates are incorrect: %#v",jobs)
	}
	if queue["pending_depth"] != int64(1) || queue["active_leases"] != int64(1) || queue["dead_letter_count"] != int64(1) {
		t.Fatalf("queue aggregates are incorrect: %#v",queue)
	}
	if workers["active"] != int64(2) || workers["stale"] != int64(1) ||
		workers["idle"] != int64(1) || workers["busy"] != int64(1) || workers["stale_busy"] != int64(1) {
		t.Fatalf("worker aggregates are incorrect: %#v", workers)
	}
	if workers["oldest_busy_seconds"].(float64) < 170 {
		t.Fatalf("busy duration should reveal stale processing: %#v", workers)
	}
	if strings.Contains(fmt.Sprintf("%#v", summary), workerIdleID) ||
		strings.Contains(fmt.Sprintf("%#v", summary), workerBusyID) ||
		strings.Contains(fmt.Sprintf("%#v", summary), workerStaleBusyID) {
		t.Fatal("worker identifiers must not be returned in aggregate summary")
	}
	if _, exists := jobs["last_error_code"]; exists {
		t.Fatal("raw error codes must not be returned")
	}
	if _, exists := summary["tenant_id"]; exists {
		t.Fatal("tenant identity must not be echoed")
	}
	other, err := store.GetOperationalSummary(ctx,otherTenant,24)
	if err != nil {
		t.Fatal(err)
	}
	if other["jobs"].(map[string]any)["total"] != int64(1) {
		t.Fatalf("cross-tenant aggregate leaked rows: %#v",other)
	}
	if other["workers"].(map[string]any)["active"] != int64(1) {
		t.Fatalf("worker aggregates crossed tenant boundaries: %#v", other["workers"])
	}
	if _, err := store.GetOperationalSummary(ctx,tenant,169); err == nil {
		t.Fatal("summary window above 168 hours must be rejected")
	}
}

func nullIfEmpty(value string) any {
	if value == "" {
		return nil
	}
	return value
}

func TestPostgresStoreReadinessChecksCoreSchema(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	if err := store.Ready(ctx); err != nil {
		t.Fatalf("migrated PostgreSQL application role should be ready: %v", err)
	}
}


func TestPostgresStoreRetrievesLatestAndPinnedTranscriptResults(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenant, _ := newUUID()
	assetID, _ := newUUID()
	transcriptID, _ := newUUID()
	speakerID, _ := newUUID()
	segmentID, _ := newUUID()
	now := time.Now().UTC()
	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO audio_assets (asset_id,tenant_id,payload,updated_at) VALUES ($1,$2,$3::jsonb,$4)",
		assetID, tenantID, `{"asset_id":"`+assetID+`","source":{"kind":"test"}}`, now)
	if err != nil {
		t.Fatal(err)
	}
	for revision, text := range map[int]string{1: "", 2: "new immutable transcript"} {
		_, err = tx.Exec(ctx, `INSERT INTO transcripts
			(tenant_id,transcript_id,asset_id,revision,language,text,provider,model,audio_sha256,generated_at)
			VALUES ($1,$2,$3,$4,'fa-IR',$5,'fixture-provider','fixture-model',$6,$7)`,
			tenantID, transcriptID, assetID, revision, text, strings.Repeat("a", 64), now.Add(time.Duration(revision)*time.Second))
		if err != nil {
			t.Fatal(err)
		}
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_speakers
		(tenant_id,transcript_id,revision,speaker_id,label,confidence)
		VALUES ($1,$2,2,$3,'speaker_1',0.99)`, tenantID, transcriptID, speakerID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_segments
		(tenant_id,transcript_id,revision,segment_id,start_ms,end_ms,text,speaker_id,confidence)
		VALUES ($1,$2,2,$3,0,1200,'new immutable transcript',$4,0.98)`,
		tenantID, transcriptID, segmentID, speakerID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_words
		(tenant_id,transcript_id,revision,segment_id,word_index,start_ms,end_ms,text,confidence)
		VALUES ($1,$2,2,$3,0,0,500,'new',0.97)`, tenantID, transcriptID, segmentID)
	if err != nil {
		t.Fatal(err)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	latest, err := store.GetTranscriptByAsset(ctx, tenantID, assetID, nil, nil, 100, 0)
	if err != nil {
		t.Fatal(err)
	}
	if latest["revision"] != 2 || latest["text"] != "new immutable transcript" {
		t.Fatalf("latest immutable revision was not selected: %#v", latest)
	}
	segments, ok := latest["segments"].([]map[string]any)
	if !ok || len(segments) != 1 {
		t.Fatalf("expected one complete segment page, got %#v", latest["segments"])
	}
	words, ok := segments[0]["words"].([]map[string]any)
	if !ok || len(words) != 1 || words[0]["text"] != "new" {
		t.Fatalf("word timestamps were not returned: %#v", segments[0]["words"])
	}
	if _, exposed := latest["tenant_id"]; exposed {
		t.Fatal("tenant identifier must not be exposed in public transcript result")
	}
	if _, exposed := latest["storage"]; exposed {
		t.Fatal("private storage references must not be exposed in public transcript result")
	}

	laterPage, err := store.GetTranscriptByAsset(ctx, tenantID, assetID, nil, nil, 1, 1)
	if err != nil {
		t.Fatal(err)
	}
	if _, exposed := laterPage["text"]; exposed {
		t.Fatal("full transcript text must not be repeated on subsequent result pages")
	}

	firstRevision := 1
	empty, err := store.GetTranscriptByAsset(ctx, tenantID, assetID, &transcriptID, &firstRevision, 100, 0)
	if err != nil {
		t.Fatal(err)
	}
	if empty["revision"] != 1 || empty["text"] != "" || len(empty["segments"].([]map[string]any)) != 0 {
		t.Fatalf("empty immutable transcript revision was not preserved: %#v", empty)
	}
	replayed, err := store.GetTranscriptByAsset(ctx, tenantID, assetID, &transcriptID, &firstRevision, 100, 0)
	if err != nil || replayed["revision"] != empty["revision"] || replayed["text"] != empty["text"] {
		t.Fatalf("read retry changed immutable result: %#v %v", replayed, err)
	}
	crossTenant, err := store.GetTranscriptByAsset(ctx, otherTenant, assetID, nil, nil, 100, 0)
	if !errors.Is(err, ErrNotFound) || crossTenant != nil {
		t.Fatalf("cross-tenant result must be hidden as not found: %#v %v", crossTenant, err)
	}
}


func TestPostgresStoreReadsWorkflowFailureByAssetWithinTenant(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenant, _ := newUUID()
	assetID, _ := newUUID()
	workflowID, _ := newUUID()
	stepID, _ := newUUID()
	now := time.Now().UTC()
	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	payload := fmt.Sprintf(
		`{"asset_id":%q,"tenant_id":%q,"state":"accepted","source":{"kind":"file_upload"},"media":{"mime_type":"audio/wav"}}`,
		assetID, tenantID,
	)
	if _, err = tx.Exec(ctx,
		"INSERT INTO audio_assets (asset_id, tenant_id, payload, updated_at) VALUES ($1,$2,$3::jsonb,$4)",
		assetID, tenantID, payload, now,
	); err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(ctx, `
		INSERT INTO workflow_runs (
			tenant_id, workflow_id, asset_id, workflow_type, workflow_version,
			idempotency_key, state, created_at, updated_at
		) VALUES ($1,$2,$3,'speech-transcription','1.0.0',$4,'failed',$5,$5)
	`, tenantID, workflowID, assetID, "speech-transcription:v1:"+assetID, now); err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(ctx, `
		INSERT INTO workflow_steps (
			tenant_id, workflow_id, step_id, ordinal, step_name, state,
			input_refs, result_refs, attempts, max_attempts, last_error_code,
			created_at, updated_at
		) VALUES ($1,$2,$3,0,'speech.transcribe','failed','{}'::jsonb,'{}'::jsonb,1,3,'STT_MODEL_NOT_FOUND',$4,$4)
	`, tenantID, workflowID, stepID, now); err != nil {
		t.Fatal(err)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	state, errorCode, err := store.GetWorkflowStatusByAsset(ctx, tenantID, assetID)
	if err != nil || state != "failed" || errorCode != "STT_MODEL_NOT_FOUND" {
		t.Fatalf("workflow status=%q error=%q err=%v", state, errorCode, err)
	}
	if _, _, err = store.GetWorkflowStatusByAsset(ctx, otherTenant, assetID); err != ErrNotFound {
		t.Fatalf("cross-tenant workflow status must be hidden, got %v", err)
	}
	if _, _, err = store.GetWorkflowStatusByAsset(ctx, tenantID, "not-a-uuid"); err != ErrNotFound {
		t.Fatalf("invalid asset identifier must be hidden as not found, got %v", err)
	}
}

func TestPostgresStoreRequestsIdempotentTenantErasure(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	sessionID, _ := newUUID()
	assetID, _ := newUUID()
	jobID, _ := newUUID()
	now := time.Now().UTC().Format(time.RFC3339Nano)
	session := map[string]any{
		"session_id": sessionID, "tenant_id": tenantID, "idempotency_key": "erasure-store-session-0001",
		"state": "receiving", "asset_id": assetID, "staging_reference": tenantID + "/" + sessionID + "/source",
		"upload": map[string]any{"expected_size_bytes": int64(4), "received_size_bytes": int64(4),
			"expected_sha256": strings.Repeat("a", 64)},
		"created_at": now, "updated_at": now,
		"expires_at": time.Now().UTC().Add(time.Hour).Format(time.RFC3339Nano),
	}
	if _, _, err := store.CreateSession(ctx, tenantID, session["idempotency_key"].(string), session, TenantLimits{}); err != nil {
		t.Fatal(err)
	}
	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO audio_assets (asset_id, tenant_id, payload, updated_at) VALUES ($1,$2,$3::jsonb,now())",
		assetID, tenantID, `{"asset_id":"`+assetID+`","storage":{"object_key":"tenant/`+tenantID+`/assets/`+assetID+`/source"}}`)
	if err != nil {
		t.Fatal(err)
	}
	transcriptID, _ := newUUID()
	eventID, _ := newUUID()
	_, err = tx.Exec(ctx, `INSERT INTO ingestion_provider_retention_events
		(event_id, tenant_id, asset_id, transcript_id, revision, provider, provider_request_id,
		 data_category, status, reason_code, evidence_source, review_after)
		VALUES ($1,$2,$3,$4,1,'deepgram','deepgram-request-123','request_metadata',
		 'retained_by_policy','DEEPGRAM_REQUEST_LOG_ACCESS_WINDOW_90D_NO_DELETION_GUARANTEE',
		 'https://developers.deepgram.com/docs/using-logs-usage',now() + interval '90 days')`,
		eventID, tenantID, assetID, transcriptID)
	if err != nil {
		t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	updated := cloneMap(session)
	updated["state"] = "receiving"
	updated["updated_at"] = time.Now().UTC().Format(time.RFC3339Nano)
	if err := store.UpdateSession(ctx, tenantID, sessionID, "receiving", updated); err != nil {
		t.Fatal(err)
	}
	// A pending job is cancelled in the same transaction as the erasure request.
	finalizing := cloneMap(updated)
	finalizing["state"] = "finalizing"
	finalizing["updated_at"] = time.Now().UTC().Format(time.RFC3339Nano)
	if _, err := store.FinalizeSession(ctx, tenantID, sessionID, jobID, 3, finalizing); err != nil {
		t.Fatalf("create pending processing job: %v", err)
	}

	erasureID, _ := newUUID()
	first, created, err := store.RequestErasure(ctx, tenantID, sessionID, erasureID, "erasure-store-idempotency-0001")
	if err != nil || !created {
		t.Fatalf("first erasure request: created=%v response=%#v err=%v", created, first, err)
	}
	second, created, err := store.RequestErasure(ctx, tenantID, sessionID, erasureID, "erasure-store-idempotency-0001")
	if err != nil || created || second["erasure_id"] != erasureID {
		t.Fatalf("idempotent replay: created=%v response=%#v err=%v", created, second, err)
	}
	status, err := store.GetErasure(ctx, tenantID, erasureID)
	if err != nil || status["state"] != "accepted" || status["provider_state"] != "retained_by_policy" || status["end_to_end_state"] != "pending" {
		t.Fatalf("erasure status must expose local acceptance and provider retention: %#v %v", status, err)
	}
	providerEvents, ok := status["provider_retention"].([]map[string]any)
	if !ok || len(providerEvents) != 1 || providerEvents[0]["request_reference"] != "deepgram-request-123" {
		t.Fatalf("provider retention references missing from status: %#v", status["provider_retention"])
	}
	completedTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = completedTx.Exec(ctx, "UPDATE ingestion_erasures SET state='completed', completed_at=now() WHERE tenant_id=$1::uuid AND erasure_id=$2::uuid", tenantID, erasureID)
	if err != nil {
		completedTx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := completedTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	status, err = store.GetErasure(ctx, tenantID, erasureID)
	if err != nil || status["local_state"] != "completed" || status["end_to_end_state"] != "retention_exception" {
		t.Fatalf("local completion must not imply end-to-end deletion: %#v %v", status, err)
	}
	backup, ok := status["backup_retention"].(map[string]any)
	if !ok || backup["state"] != "unknown" {
		t.Fatalf("unconfigured backup expiry must remain unknown: %#v", status["backup_retention"])
	}
	legalHold, ok := status["legal_hold"].(map[string]any)
	if !ok || legalHold["state"] != "not_required" || legalHold["provider_state"] != "not_required" {
		t.Fatalf("installed legal hold registry with no applicable local/provider holds must report not_required: %#v", status["legal_hold"])
	}

	// Local erasure removes the audio asset row, but the provider-retention event
	// is deliberately durable and remains the anchor for a provider-only hold.
	deleteAssetTx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = deleteAssetTx.Exec(ctx, "DELETE FROM audio_assets WHERE tenant_id=$1::uuid AND asset_id=$2::uuid", tenantID, assetID); err != nil {
		deleteAssetTx.Rollback(ctx)
		t.Fatalf("simulate completed local asset deletion: %v", err)
	}
	if err := deleteAssetTx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	operatorRef := strings.Repeat("b", 64)
	reviewAfter := time.Now().UTC().Add(24 * time.Hour)
	registerProviderHold := func(scopeType, scopeID string, categories []string) string {
		t.Helper()
		holdID, err := newUUID()
		if err != nil {
			t.Fatal(err)
		}
		_, err = store.CreateLegalHold(ctx, tenantID, holdID, operatorRef, LegalHoldInput{
			ScopeType: scopeType, ScopeID: scopeID, DataCategories: categories,
			ReasonReference: "provider-only-retention-matter", ReviewAfter: reviewAfter,
		})
		if err != nil {
			t.Fatalf("register %s provider-data hold: %v", scopeType, err)
		}
		return holdID
	}
	assertProviderHold := func(expected string) {
		t.Helper()
		current, err := store.GetErasure(ctx, tenantID, erasureID)
		if err != nil {
			t.Fatalf("read erasure after provider hold %q: %v", expected, err)
		}
		currentHold, ok := current["legal_hold"].(map[string]any)
		if !ok || currentHold["state"] != "not_required" || currentHold["provider_state"] != expected {
			t.Fatalf("local/provider hold states must remain separate; expected provider=%s: %#v", expected, current["legal_hold"])
		}
		if expected == "active" && current["end_to_end_state"] != "retention_exception" {
			t.Fatalf("active provider-data hold must prevent end-to-end completion: %#v", current)
		}
		if _, exists := currentHold["reason_reference"]; exists {
			t.Fatal("erasure response must not expose the sensitive legal reference")
		}
	}
	releaseProviderHold := func(holdID string) {
		t.Helper()
		if _, err := store.ReleaseLegalHold(ctx, tenantID, holdID, operatorRef, "AUTHORITY_RELEASED"); err != nil {
			t.Fatalf("release provider-data hold %s: %v", holdID, err)
		}
	}

	assetHoldID := registerProviderHold("asset", assetID, []string{"request_metadata"})
	assertProviderHold("active")
	releaseProviderHold(assetHoldID)
	assertProviderHold("released")

	sessionHoldID := registerProviderHold("session", sessionID, []string{"summarized_usage"})
	assertProviderHold("active")
	releaseProviderHold(sessionHoldID)

	tenantHoldID := registerProviderHold("tenant", "", []string{"all_provider_data"})
	assertProviderHold("active")
	releaseProviderHold(tenantHoldID)

	// Expired provider holds must remain distinguishable even when an older
	// released hold exists for the same tenant.
	expiredHoldID, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	expiresAt := time.Now().UTC().Add(750 * time.Millisecond)
	expiryReviewAfter := time.Now().UTC().Add(250 * time.Millisecond)
	_, err = store.CreateLegalHold(ctx, tenantID, expiredHoldID, operatorRef, LegalHoldInput{
		ScopeType: "tenant", DataCategories: []string{"external_provider_data"},
		ReasonReference: "provider-expiry-matter", ReviewAfter: expiryReviewAfter, ExpiresAt: &expiresAt,
	})
	if err != nil {
		t.Fatalf("register expiring provider-data hold: %v", err)
	}
	time.Sleep(time.Until(expiresAt) + 25*time.Millisecond)
	assertProviderHold("expired")

	otherTenant, _ := newUUID()
	if _, err := store.GetErasure(ctx, otherTenant, erasureID); err != ErrNotFound {
		t.Fatalf("cross-tenant erasure must be hidden, got %v", err)
	}
	sessionAfter, err := store.GetSession(ctx, tenantID, sessionID)
	if err != nil || sessionAfter["state"] != "cancelled" {
		t.Fatalf("active session was not cancelled: %#v %v", sessionAfter, err)
	}
	_, job, err := store.GetStatus(ctx, tenantID, sessionID)
	if err != nil || job["state"] != "cancelled" {
		t.Fatalf("processing job was not cancelled: %#v %v", job, err)
	}
}


func TestPostgresStoreLegalHoldLifecycleAndTenantIsolation(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenantID, _ := newUUID()
	holdID, _ := newUUID()
	actorRef := strings.Repeat("a", 64)
	reviewAfter := time.Now().UTC().Add(24 * time.Hour)
	created, err := store.CreateLegalHold(ctx, tenantID, holdID, actorRef, LegalHoldInput{
		ScopeType: "tenant",
		DataCategories: []string{"audio_transcript_content"},
		ReasonReference: "matter-reference-test-only",
		ReviewAfter: reviewAfter,
	})
	if err != nil {
		t.Fatalf("create legal hold: %v", err)
	}
	if created["state"] != "active" {
		t.Fatalf("new legal hold state = %v, want active", created["state"])
	}
	if _, exists := created["reason_reference"]; exists {
		t.Fatal("legal reference must not be returned by the registry API")
	}
	if _, exists := created["owner_actor_ref"]; exists {
		t.Fatal("actor digest must not be returned by the registry API")
	}

	if _, err := store.GetLegalHold(ctx, otherTenantID, holdID); err != ErrNotFound {
		t.Fatalf("cross-tenant legal hold lookup must be hidden, got %v", err)
	}
	nextReview := time.Now().UTC().Add(48 * time.Hour)
	reviewed, err := store.ReviewLegalHold(ctx, tenantID, holdID, actorRef, nextReview)
	if err != nil {
		t.Fatalf("review legal hold: %v", err)
	}
	if reviewed["reviewed_at"] == nil {
		t.Fatalf("review event timestamp missing: %#v", reviewed)
	}
	released, err := store.ReleaseLegalHold(ctx, tenantID, holdID, actorRef, "AUTHORITY_RELEASED")
	if err != nil {
		t.Fatalf("release legal hold: %v", err)
	}
	if released["state"] != "released" || released["released_at"] == nil {
		t.Fatalf("released legal hold state/timestamp invalid: %#v", released)
	}
	if _, err := store.ReleaseLegalHold(ctx, tenantID, holdID, actorRef, "AUTHORITY_RELEASED"); err != ErrConflict {
		t.Fatalf("releasing an already released hold must conflict, got %v", err)
	}
}


func TestPostgresStoreCreatesIdempotentTenantScopedStructuredExtractionWorkflow(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenant, _ := newUUID()
	assetID, _ := newUUID()
	transcriptID, _ := newUUID()
	segmentID, _ := newUUID()
	now := time.Now().UTC()
	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx,
		"INSERT INTO audio_assets (asset_id, tenant_id, payload, updated_at) VALUES ($1,$2,$3::jsonb,$4)",
		assetID, tenantID, `{"asset_id":"`+assetID+`","source":{"kind":"test"}}`, now,
	)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcripts
		(tenant_id, transcript_id, asset_id, revision, language, text, provider, model, audio_sha256, generated_at)
		VALUES ($1,$2,$3,1,'fa','جلسه فروش فردا','faster-whisper','small',$4,$5)`,
		tenantID, transcriptID, assetID, strings.Repeat("a", 64), now,
	)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_segments
		(tenant_id,transcript_id,revision,segment_id,start_ms,end_ms,text)
		VALUES ($1,$2,1,$3,1200,2400,'جلسه فروش فردا')`,
		tenantID, transcriptID, segmentID,
	)
	if err != nil {
		t.Fatal(err)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	first, err := store.CreateStructuredExtraction(ctx, tenantID, transcriptID, 1)
	if err != nil {
		t.Fatalf("create extraction workflow: %v", err)
	}
	extractionID, _ := first["extraction_id"].(string)
	expectedID := uuid5URL(tenantID + ":structured-extraction:" + transcriptID + ":1")
	if extractionID != expectedID || first["state"] != "pending" {
		t.Fatalf("unexpected first extraction response: %#v", first)
	}
	second, err := store.CreateStructuredExtraction(ctx, tenantID, transcriptID, 1)
	if err != nil {
		t.Fatalf("idempotent extraction retry: %v", err)
	}
	if second["extraction_id"] != extractionID || second["state"] != "pending" {
		t.Fatalf("retry created a different workflow: %#v", second)
	}
	status, err := store.GetStructuredExtraction(ctx, tenantID, extractionID)
	if err != nil {
		t.Fatalf("get extraction workflow: %v", err)
	}
	if status["state"] != "pending" || status["transcript_id"] != transcriptID {
		t.Fatalf("unexpected extraction status: %#v", status)
	}
	if _, err = store.GetStructuredExtraction(ctx, otherTenant, extractionID); err != ErrNotFound {
		t.Fatalf("cross-tenant extraction lookup must be hidden, got %v", err)
	}
}

func TestPostgresEvidenceExcerptReadGuardBlocksErasureAndEnforcesTenantBudget(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 12*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantID, _ := newUUID()
	assetID, _ := newUUID()
	sessionID, _ := newUUID()
	transcriptID, _ := newUUID()
	segmentID, _ := newUUID()
	now := time.Now().UTC()
	digest := strings.Repeat("a", 64)
	asset := map[string]any{
		"schema_version": "1.0.0",
		"asset_id": assetID,
		"tenant_id": tenantID,
		"media": map[string]any{
			"mime_type": "audio/wav", "container_format": "wav", "codec": "pcm_s16le",
			"duration_ms": 1000, "size_bytes": 100, "sample_rate_hz": 16000,
			"channels": 1, "audio_track_index": 0,
		},
		"integrity": map[string]any{"algorithm": "sha256", "digest": digest},
		"storage": map[string]any{
			"provider": "local",
			"object_key": "tenant/" + tenantID + "/assets/" + assetID + "/source",
		},
		"state": "accepted",
		"created_at": now.Format(time.RFC3339Nano),
		"updated_at": now.Format(time.RFC3339Nano),
	}
	assetJSON, err := json.Marshal(asset)
	if err != nil {
		t.Fatal(err)
	}
	sessionJSON, err := json.Marshal(map[string]any{
		"session_id": sessionID, "asset_id": assetID, "tenant_id": tenantID, "state": "completed",
	})
	if err != nil {
		t.Fatal(err)
	}

	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO audio_assets (asset_id, tenant_id, payload, updated_at) VALUES ($1,$2,$3::jsonb,$4)", assetID, tenantID, assetJSON, now)
	if err != nil {
		_ = tx.Rollback(ctx)
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, "INSERT INTO ingestion_sessions (session_id, tenant_id, idempotency_key, state, payload, updated_at) VALUES ($1,$2,$3,'completed',$4::jsonb,$5)", sessionID, tenantID, "excerpt-read-session-0001", sessionJSON, now)
	if err != nil {
		_ = tx.Rollback(ctx)
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcripts
		(tenant_id, transcript_id, asset_id, revision, language, text, provider, model, audio_sha256, generated_at)
		VALUES ($1,$2,$3,1,'en','hello','test','test-model',$4,$5)`, tenantID, transcriptID, assetID, digest, now)
	if err != nil {
		_ = tx.Rollback(ctx)
		t.Fatal(err)
	}
	_, err = tx.Exec(ctx, `INSERT INTO transcript_segments
		(tenant_id, transcript_id, revision, segment_id, start_ms, end_ms, text)
		VALUES ($1,$2,1,$3,100,600,'hello')`, tenantID, transcriptID, segmentID)
	if err != nil {
		_ = tx.Rollback(ctx)
		t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}

	if err := store.ReserveEvidenceExcerptBudget(ctx, tenantID, 1); err != nil {
		t.Fatalf("first tenant excerpt request should be admitted: %v", err)
	}
	if err := store.ReserveEvidenceExcerptBudget(ctx, tenantID, 1); !errors.Is(err, ErrEvidenceExcerptRateLimited) {
		t.Fatalf("second request in the same minute should be rate limited, got %v", err)
	}
	otherTenant, _ := newUUID()
	if err := store.ReserveEvidenceExcerptBudget(ctx, otherTenant, 1); err != nil {
		t.Fatalf("tenant budget must be isolated: %v", err)
	}

	reference := EvidenceReference{
		SchemaVersion: "1.0.0", TranscriptID: transcriptID, TranscriptRevision: 1,
		SegmentID: segmentID, StartChar: 0, EndChar: 5, Quote: "hello",
	}
	readGuard, err := store.AcquireEvidenceReadGuard(ctx, tenantID, reference)
	if err != nil {
		t.Fatalf("acquire excerpt read guard: %v", err)
	}
	if readGuard.Object.ObjectKey != "tenant/"+tenantID+"/assets/"+assetID+"/source" ||
		readGuard.Object.SizeBytes != 100 || readGuard.Object.SHA256 != digest {
		_ = readGuard.Close()
		t.Fatalf("unexpected guarded audio object metadata: %#v", readGuard.Object)
	}

	erasureID, _ := newUUID()
	erasureDone := make(chan error, 1)
	go func() {
		_, created, requestErr := store.RequestErasure(ctx, tenantID, sessionID, erasureID, "excerpt-read-erasure-0001")
		if requestErr == nil && !created {
			requestErr = errors.New("erasure request unexpectedly reused an existing record")
		}
		erasureDone <- requestErr
	}()
	select {
	case requestErr := <-erasureDone:
		_ = readGuard.Close()
		t.Fatalf("erasure request completed while excerpt read guard was held: %v", requestErr)
	case <-time.After(200 * time.Millisecond):
	}
	if err := readGuard.Close(); err != nil {
		t.Fatalf("release excerpt read guard: %v", err)
	}
	select {
	case requestErr := <-erasureDone:
		if requestErr != nil {
			t.Fatalf("erasure request should resume after excerpt read: %v", requestErr)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("erasure request did not resume after excerpt read guard released")
	}
	if _, err := store.ResolveEvidence(ctx, tenantID, reference); !errors.Is(err, ErrEvidenceUnavailable) {
		t.Fatalf("new excerpt resolution must fail closed after erasure acceptance, got %v", err)
	}
}


func TestPostgresWebhookSubscriptionsAreTenantScopedAndAuditable(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" {
		t.Skip("PostgreSQL application DSN is not configured")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()

	tenantA, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	tenantB, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	subscriptionID, err := newUUID()
	if err != nil {
		t.Fatal(err)
	}
	keyID, err := newWebhookKeyID()
	if err != nil {
		t.Fatal(err)
	}
	vault, err := NewWebhookSecretVault([]byte(strings.Repeat("k", 32)))
	if err != nil {
		t.Fatal(err)
	}
	secret, err := newWebhookSecret()
	if err != nil {
		t.Fatal(err)
	}
	ciphertext, nonce, err := vault.Encrypt(secret)
	if err != nil {
		t.Fatal(err)
	}
	subscription := WebhookSubscription{
		ID: subscriptionID, EndpointURL: "https://hooks.example.com/events",
		EventTypes: []string{"ingestion.created"}, Enabled: true,
		KeyID: keyID, SecretCiphertext: ciphertext, SecretNonce: nonce,
	}
	if err := store.CreateWebhookSubscription(ctx, tenantA, subscription); err != nil {
		t.Fatalf("create tenant A subscription: %v", err)
	}
	listedA, err := store.ListWebhookSubscriptions(ctx, tenantA)
	if err != nil || len(listedA) != 1 {
		t.Fatalf("tenant A list: %#v, %v", listedA, err)
	}
	if len(listedA[0].SecretCiphertext) != 0 || len(listedA[0].SecretNonce) != 0 {
		t.Fatal("subscription list must not return encrypted secret material")
	}
	listedB, err := store.ListWebhookSubscriptions(ctx, tenantB)
	if err != nil || len(listedB) != 0 {
		t.Fatalf("tenant B must not see tenant A subscription: %#v, %v", listedB, err)
	}
	if _, err := store.GetWebhookSubscription(ctx, tenantB, subscriptionID); !errors.Is(err, ErrNotFound) {
		t.Fatalf("cross-tenant subscription read should be not found, got %v", err)
	}

	since := time.Now().UTC().Add(-time.Hour)
	if err := store.RecordAuditEvent(ctx, tenantA, "", "", "ingestion.created", "succeeded", "", map[string]any{
		"result_state": "ready", "source_text": "private transcript must not be exposed",
	}); err != nil { t.Fatalf("record tenant A event: %v", err) }
	if err := store.RecordAuditEvent(ctx, tenantB, "", "", "ingestion.created", "succeeded", "", map[string]any{
		"result_state": "other-tenant",
	}); err != nil { t.Fatalf("record tenant B event: %v", err) }
	eventsA, err := store.ListTenantEvents(ctx, tenantA, []string{"ingestion.created"}, since, "", 10)
	if err != nil || len(eventsA) != 1 {
		t.Fatalf("tenant A events: %#v, %v", eventsA, err)
	}
	if eventsA[0].SchemaVersion != webhookEventSchemaVersion || eventsA[0].Metadata["result_state"] != "ready" {
		t.Fatalf("unexpected tenant A event envelope: %#v", eventsA[0])
	}
	if _, leaked := eventsA[0].Metadata["source_text"]; leaked {
		t.Fatal("private transcript metadata leaked into webhook polling")
	}
	eventsB, err := store.ListTenantEvents(ctx, tenantB, []string{"ingestion.created"}, since, "", 10)
	if err != nil || len(eventsB) != 1 {
		t.Fatalf("tenant B events: %#v, %v", eventsB, err)
	}
	if eventsA[0].ID == eventsB[0].ID {
		t.Fatal("tenant event IDs unexpectedly collided")
	}
	afterCursor, err := store.ListTenantEvents(ctx, tenantA, []string{"ingestion.created"}, eventsA[0].OccurredAt, eventsA[0].ID, 10)
	if err != nil || len(afterCursor) != 0 {
		t.Fatalf("cursor should not replay an already-read event: %#v, %v", afterCursor, err)
	}

	newKeyID, err := newWebhookKeyID()
	if err != nil {
		t.Fatal(err)
	}
	newSecret, err := newWebhookSecret()
	if err != nil {
		t.Fatal(err)
	}
	newCiphertext, newNonce, err := vault.Encrypt(newSecret)
	if err != nil {
		t.Fatal(err)
	}
	rotated, err := store.RotateWebhookSubscriptionSecret(ctx, tenantA, subscriptionID, newKeyID, newCiphertext, newNonce, time.Now().UTC().Add(webhookRotationOverlap))
	if err != nil {
		t.Fatalf("rotate subscription secret: %v", err)
	}
	if rotated.KeyID != newKeyID || rotated.PreviousKeyID != keyID || rotated.PreviousValidUntil == nil {
		t.Fatalf("rotation did not preserve the bounded previous-key overlap: %#v", rotated)
	}
	rotated.Enabled = false
	if err := store.UpdateWebhookSubscription(ctx, tenantA, rotated); err != nil {
		t.Fatalf("disable subscription: %v", err)
	}
	if err := store.DeleteWebhookSubscription(ctx, tenantA, subscriptionID); err != nil {
		t.Fatalf("soft-delete subscription: %v", err)
	}
	if _, err := store.GetWebhookSubscription(ctx, tenantA, subscriptionID); !errors.Is(err, ErrNotFound) {
		t.Fatalf("deleted subscription should be hidden, got %v", err)
	}
}


func TestPostgresWebhookDeliveryOutboxRetryDeadLetterReplayAndTenantIsolation(t *testing.T) {
	dsn := os.Getenv("VOXPIPE_TEST_POSTGRES_APP_DSN")
	if dsn == "" { t.Skip("PostgreSQL application DSN is not configured") }
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	store, err := NewPostgresStore(ctx, dsn)
	if err != nil { t.Fatal(err) }
	defer store.Close()

	tenantID, _ := newUUID()
	otherTenant, _ := newUUID()
	subscriptionID, _ := newUUID()
	workerID, _ := newUUID()
	vault, err := NewWebhookSecretVault([]byte("0123456789abcdef0123456789abcdef"))
	if err != nil { t.Fatal(err) }
	ciphertext, nonce, err := vault.Encrypt("integration-webhook-secret")
	if err != nil { t.Fatal(err) }
	deliverySecret := WebhookSubscription{
		ID: subscriptionID, EndpointURL: "https://hooks.example.com/events",
		EventTypes: []string{"ingestion.created"}, Enabled: true,
		KeyID: "whk_0123456789abcdef", SecretCiphertext: ciphertext, SecretNonce: nonce,
	}
	if err := store.CreateWebhookSubscription(ctx, tenantID, deliverySecret); err != nil {
		t.Fatalf("create tenant webhook subscription: %v", err)
	}
	if err := store.RecordAuditEvent(ctx, tenantID, "", "", "ingestion.created", "succeeded", "", map[string]any{"result_state":"accepted"}); err != nil {
		t.Fatalf("record event and enqueue delivery atomically: %v", err)
	}
	job, err := store.ClaimNextWebhookDelivery(ctx, tenantID, workerID, 10*time.Second)
	if err != nil || job == nil {
		t.Fatalf("claim durable delivery after event commit: job=%+v err=%v", job, err)
	}
	if job.TenantID != tenantID || job.SubscriptionID != subscriptionID || job.Event.DeliveryID != job.DeliveryID || job.Event.ID != job.EventID {
		t.Fatalf("claimed delivery lost tenant or stable event/delivery identity: %+v", job)
	}
	if err := store.CompleteWebhookDelivery(ctx, tenantID, workerID, job.AttemptID, WebhookDeliveryResult{
		Retryable: true, HTTPStatus: 503, ErrorCode: "WEBHOOK_REMOTE_REJECTED",
	}); err != nil { t.Fatalf("persist retryable attempt: %v", err) }
	detail, err := store.GetWebhookDelivery(ctx, tenantID, subscriptionID, job.DeliveryID)
	if err != nil { t.Fatal(err) }
	if detail.Delivery.State != "pending" || detail.Delivery.AttemptCount != 1 || len(detail.Attempts) != 1 || detail.Attempts[0].State != "retry_scheduled" {
		t.Fatalf("retry state/history is inconsistent: %+v", detail)
	}

	tx, err := store.beginTenant(ctx, tenantID)
	if err != nil { t.Fatal(err) }
	if _, err := tx.Exec(ctx, "UPDATE webhook_deliveries SET next_attempt_at=now()-interval '1 second' WHERE tenant_id=$1::uuid AND delivery_id=$2::uuid", tenantID, job.DeliveryID); err != nil {
		_ = tx.Rollback(ctx); t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil { t.Fatal(err) }
	retryJob, err := store.ClaimNextWebhookDelivery(ctx, tenantID, workerID, 10*time.Second)
	if err != nil || retryJob == nil || retryJob.DeliveryID != job.DeliveryID || retryJob.AttemptNumber != 2 {
		t.Fatalf("retry must retain delivery identity and increment attempt: job=%+v err=%v", retryJob, err)
	}
	if err := store.CompleteWebhookDelivery(ctx, tenantID, workerID, retryJob.AttemptID, WebhookDeliveryResult{
		HTTPStatus: 400, ErrorCode: "WEBHOOK_REMOTE_REJECTED",
	}); err != nil { t.Fatalf("persist terminal failure: %v", err) }
	detail, err = store.GetWebhookDelivery(ctx, tenantID, subscriptionID, job.DeliveryID)
	if err != nil { t.Fatal(err) }
	if detail.Delivery.State != "dead_letter" || detail.Delivery.LastErrorCode != "WEBHOOK_REMOTE_REJECTED" ||
		len(detail.Attempts) != 2 || detail.Attempts[1].State != "dead_lettered" {
		t.Fatalf("terminal failure was not recoverable with reason history: %+v", detail)
	}

	if _, err := store.GetWebhookDelivery(ctx, otherTenant, subscriptionID, job.DeliveryID); err != ErrNotFound {
		t.Fatalf("cross-tenant delivery read must be hidden, got %v", err)
	}
	if _, err := store.ListWebhookDeliveries(ctx, otherTenant, subscriptionID, "", nil, 10); err != ErrNotFound {
		t.Fatalf("cross-tenant delivery listing must be hidden, got %v", err)
	}
	replayed, err := store.ReplayWebhookDelivery(ctx, tenantID, subscriptionID, job.DeliveryID)
	if err != nil { t.Fatalf("authorized tenant replay: %v", err) }
	if replayed.State != "pending" || replayed.CycleNumber != 2 || replayed.ReplayCount != 1 || replayed.AttemptCount != 0 {
		t.Fatalf("replay did not start a fresh auditable cycle: %+v", replayed)
	}
	if _, err := store.ReplayWebhookDelivery(ctx, tenantID, subscriptionID, job.DeliveryID); err != ErrConflict {
		t.Fatalf("replay of non-dead-letter state must conflict, got %v", err)
	}
	// Reclaim the replayed delivery, then disable the subscription while the
	// worker owns a lease. Both the delivery and its started attempt must be cancelled.
	leasedReplay, err := store.ClaimNextWebhookDelivery(ctx, tenantID, workerID, 10*time.Second)
	if err != nil || leasedReplay == nil || leasedReplay.DeliveryID != job.DeliveryID {
		t.Fatalf("claim replay cycle before disable: job=%+v err=%v", leasedReplay, err)
	}
	subscription, err := store.GetWebhookSubscription(ctx, tenantID, subscriptionID)
	if err != nil { t.Fatal(err) }
	subscription.Enabled = false
	if err := store.UpdateWebhookSubscription(ctx, tenantID, subscription); err != nil {
		t.Fatalf("disable subscription with leased delivery: %v", err)
	}
	detail, err = store.GetWebhookDelivery(ctx, tenantID, subscriptionID, job.DeliveryID)
	if err != nil { t.Fatal(err) }
	if detail.Delivery.State != "cancelled" || detail.Attempts[len(detail.Attempts)-1].State != "cancelled" {
		t.Fatalf("disabling a subscription must cancel the lease and its attempt: %+v", detail)
	}
	if err := store.CompleteWebhookDelivery(ctx, tenantID, workerID, leasedReplay.AttemptID, WebhookDeliveryResult{Delivered: true, HTTPStatus: 204}); err != ErrLeaseLost {
		t.Fatalf("a cancelled lease must fence late worker completion, got %v", err)
	}
	// Recent terminal work remains inside retention; only expired terminal rows are pruned.
	if pruned, err := store.PruneWebhookDeliveries(ctx, tenantID, 1, 100); err != nil || pruned != 0 {
		t.Fatalf("recent terminal delivery must remain inside retention: pruned=%d err=%v", pruned, err)
	}
	tx, err = store.beginTenant(ctx, tenantID)
	if err != nil { t.Fatal(err) }
	if _, err := tx.Exec(ctx, "UPDATE webhook_deliveries SET state='succeeded',delivered_at=now()-interval '2 days',dead_lettered_at=NULL,cancelled_at=NULL WHERE tenant_id=$1::uuid AND delivery_id=$2::uuid", tenantID, job.DeliveryID); err != nil {
		_ = tx.Rollback(ctx); t.Fatal(err)
	}
	if err := tx.Commit(ctx); err != nil { t.Fatal(err) }
	if pruned, err := store.PruneWebhookDeliveries(ctx, tenantID, 1, 100); err != nil || pruned != 1 {
		t.Fatalf("old terminal delivery should be pruned: pruned=%d err=%v", pruned, err)
	}
	if _, err := store.GetWebhookDelivery(ctx, tenantID, subscriptionID, job.DeliveryID); err != ErrNotFound {
		t.Fatalf("pruned terminal delivery and attempts should be absent, got %v", err)
	}
	summary, err := store.GetOperationalSummary(ctx, tenantID, 24)
	if err != nil { t.Fatalf("tenant webhook operational metrics: %v", err) }
	webhooks := summary["webhooks"].(map[string]any)
	queue := webhooks["queue"].(map[string]any)
	if queue["pending_depth"] != int64(0) || webhooks["retry_count"] != int64(0) {
		t.Fatalf("webhook queue metrics missing durable replay/retry evidence: %#v", webhooks)
	}
}

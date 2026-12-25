package httpapi

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"time"

)

type ConversationTimelineStore interface {
	GetConversationTimeline(context.Context, string, string, *int) (map[string]any, error)
}

type timelineTurn struct {
	id        string
	startMS   int64
	endMS     int64
	speakerID *string
	segments  []string
	texts     map[string]string
}

func (s *Server) getConversationTimingAnnotations(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeTranscriptRead)
	if !ok {
		return
	}
	transcriptID := r.PathValue("transcript_id")
	if !isUUID(transcriptID) {
		writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_ID", "transcript_id must be a UUID")
		return
	}
	query := r.URL.Query()
	allowed := map[string]bool{
		"revision": true, "type": true, "speaker_id": true,
		"start_ms": true, "end_ms": true, "limit": true, "offset": true,
	}
	for key, values := range query {
		if !allowed[key] || len(values) != 1 {
			writeError(w, http.StatusBadRequest, "INVALID_TIMELINE_FILTER", "Timeline filters are invalid")
			return
		}
	}
	var revision *int
	if values, exists := query["revision"]; exists {
		value, err := strconv.Atoi(values[0])
		if err != nil || value < 1 {
			writeError(w, http.StatusBadRequest, "INVALID_REVISION", "revision must be a positive integer")
			return
		}
		revision = &value
	}
	annotationType := query.Get("type")
	if annotationType != "" && annotationType != "pause" && annotationType != "silence" && annotationType != "overlap" && annotationType != "response_latency" {
		writeError(w, http.StatusBadRequest, "INVALID_ANNOTATION_TYPE", "type is not supported")
		return
	}
	speakerID := query.Get("speaker_id")
	if speakerID != "" && !isUUID(speakerID) {
		writeError(w, http.StatusBadRequest, "INVALID_SPEAKER_ID", "speaker_id must be a UUID")
		return
	}
	if speakerID != "" {
		speakerID = strings.ToLower(speakerID)
	}
	var startMS, endMS *int64
	if values, exists := query["start_ms"]; exists {
		value, err := strconv.ParseInt(values[0], 10, 64)
		if err != nil || value < 0 {
			writeError(w, http.StatusBadRequest, "INVALID_START_MS", "start_ms must be a non-negative integer")
			return
		}
		startMS = &value
	}
	if values, exists := query["end_ms"]; exists {
		value, err := strconv.ParseInt(values[0], 10, 64)
		if err != nil || value < 1 {
			writeError(w, http.StatusBadRequest, "INVALID_END_MS", "end_ms must be a positive integer")
			return
		}
		endMS = &value
	}
	if startMS != nil && endMS != nil && *endMS <= *startMS {
		writeError(w, http.StatusBadRequest, "INVALID_TIME_RANGE", "end_ms must be greater than start_ms")
		return
	}
	limit, err := parseBoundedQueryInt(query, "limit", 20, 1, 100)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_LIMIT", "limit must be between 1 and 100")
		return
	}
	offset, err := parseBoundedQueryInt(query, "offset", 0, 0, 10000)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_OFFSET", "offset must be between 0 and 10000")
		return
	}
	store, supported := s.store.(ConversationTimelineStore)
	if !supported {
		writeError(w, http.StatusServiceUnavailable, "TIMELINE_NOT_AVAILABLE", "Conversation timing annotations are not enabled by this store")
		return
	}
	timeline, err := store.GetConversationTimeline(r.Context(), principal.TenantID, transcriptID, revision)
	if errors.Is(err, ErrNotFound) {
		writeError(w, http.StatusNotFound, "TRANSCRIPT_NOT_FOUND", "Transcript revision was not found")
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "TIMELINE_UNAVAILABLE", "Conversation timing annotations could not be loaded")
		return
	}
	transcriptID, _ = timeline["transcript_id"].(string)
	annotations := deriveConversationTimingAnnotations(timeline)
	filtered := make([]map[string]any, 0, len(annotations))
	for _, annotation := range annotations {
		if annotationType != "" && annotation["annotation_type"] != annotationType {
			continue
		}
		if speakerID != "" && !annotationHasSpeaker(annotation, speakerID) {
			continue
		}
		annotationStart, _ := annotation["start_ms"].(int64)
		annotationEnd, _ := annotation["end_ms"].(int64)
		if startMS != nil && annotationEnd <= *startMS {
			continue
		}
		if endMS != nil && annotationStart >= *endMS {
			continue
		}
		filtered = append(filtered, annotation)
	}
	total := len(filtered)
	if offset >= total {
		filtered = []map[string]any{}
	} else {
		stop := offset + limit
		if stop > total {
			stop = total
		}
		filtered = filtered[offset:stop]
	}
	revisionValue, _ := timeline["transcript_revision"].(int)
	if err := s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "conversation.timing_annotations.read", "succeeded", "", map[string]any{"revision": revisionValue}); err != nil {
		writeError(w, http.StatusInternalServerError, "AUDIT_UNAVAILABLE", "The timing annotation read could not be audited")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"schema_version": "1.0.0",
		"transcript_id": transcriptID,
		"transcript_revision": revisionValue,
		"algorithm": "voxpipe.conversation-timing",
		"algorithm_version": "1.0.0",
		"items": filtered,
		"limit": limit,
		"offset": offset,
		"total": total,
	})
}

func annotationHasSpeaker(annotation map[string]any, speakerID string) bool {
	if annotation["speaker_id"] == speakerID {
		return true
	}
	ids, _ := annotation["speaker_ids"].([]string)
	for _, id := range ids {
		if id == speakerID {
			return true
		}
	}
	return false
}

func deriveConversationTimingAnnotations(timeline map[string]any) []map[string]any {
	turns, _ := timeline["turns"].([]map[string]any)
	transcriptID, _ := timeline["transcript_id"].(string)
	revision, _ := timeline["transcript_revision"].(int)
	annotations := make([]map[string]any, 0)
	add := func(kind string, start, end int64, sources []map[string]any, extra map[string]any) {
		turnIDs := make([]string, 0, len(sources))
		segmentSet := map[string]bool{}
		evidence := make([]map[string]any, 0)
		for _, turn := range sources {
			turnID, _ := turn["turn_id"].(string)
			turnIDs = append(turnIDs, turnID)
			segmentIDs, _ := turn["source_segment_ids"].([]string)
			texts, _ := turn["_source_segment_texts"].(map[string]string)
			for _, segmentID := range segmentIDs {
				segmentSet[segmentID] = true
				if reference := evidenceReferenceForSegment(transcriptID, revision, segmentID, texts[segmentID], 0); reference != nil {
					evidence = append(evidence, reference)
				}
			}
		}
		segmentIDs := make([]string, 0, len(segmentSet))
		for id := range segmentSet {
			segmentIDs = append(segmentIDs, id)
		}
		sort.Strings(segmentIDs)
		identity := fmt.Sprintf("%s:%d:%s:%d:%d:%s", transcriptID, revision, kind, start, end, strings.Join(turnIDs, ":"))
		item := map[string]any{
			"annotation_id": identity,
			"annotation_type": kind,
			"start_ms": start,
			"end_ms": end,
			"duration_ms": end - start,
			"unit": "ms",
			"confidence": nil,
			"confidence_state": "not_calibrated",
			"algorithm": "voxpipe.conversation-timing",
			"algorithm_version": "1.0.0",
			"transcript_id": transcriptID,
			"transcript_revision": revision,
			"source_turn_ids": turnIDs,
			"source_segment_ids": segmentIDs,
			"evidence_references": evidence,
		}
		for key, value := range extra {
			item[key] = value
		}
		annotations = append(annotations, item)
	}

	bySpeaker := map[string][]map[string]any{}
	for _, turn := range turns {
		speaker, _ := turn["speaker_id"].(string)
		state, _ := turn["speaker_state"].(string)
		if state == "assigned" && speaker != "" {
			bySpeaker[speaker] = append(bySpeaker[speaker], turn)
		}
	}
	for speaker, stream := range bySpeaker {
		sort.Slice(stream, func(i, j int) bool {
			return stream[i]["start_ms"].(int64) < stream[j]["start_ms"].(int64)
		})
		for index := 1; index < len(stream); index++ {
			previous, current := stream[index-1], stream[index]
			start := previous["end_ms"].(int64)
			end := current["start_ms"].(int64)
			if end-start >= 300 {
				add("pause", start, end, []map[string]any{previous, current}, map[string]any{
					"speaker_id": speaker, "availability": "available",
					"derivation": "same-speaker gap between consecutive turns >= 300 ms",
				})
			}
		}
	}
	for index := 1; index < len(turns); index++ {
		previous, current := turns[index-1], turns[index]
		gapStart, gapEnd := previous["end_ms"].(int64), current["start_ms"].(int64)
		if gapEnd-gapStart >= 300 {
			add("silence", gapStart, gapEnd, []map[string]any{previous, current},
				map[string]any{"availability": "available", "interpretation": "transcript_gap_proxy",
					"derivation": "gap between consecutive transcript turns >= 300 ms; not frame-level VAD"})
		}
	}
	for i, left := range turns {
		for _, right := range turns[i+1:] {
			leftStart, leftEnd := left["start_ms"].(int64), left["end_ms"].(int64)
			rightStart, rightEnd := right["start_ms"].(int64), right["end_ms"].(int64)
			if rightStart >= leftEnd {
				break
			}
			leftSpeaker, _ := left["speaker_id"].(string)
			rightSpeaker, _ := right["speaker_id"].(string)
			if leftSpeaker != "" && rightSpeaker != "" && leftSpeaker != rightSpeaker {
				overlapKind := "overlapping_entry"
				if leftStart == rightStart { overlapKind = "simultaneous_speech" }
				add("overlap", maxInt64(leftStart, rightStart), minInt64(leftEnd, rightEnd),
					[]map[string]any{left, right}, map[string]any{
						"speaker_ids": []string{leftSpeaker, rightSpeaker},
						"availability": "available",
						"interpretation": "temporal_overlap_only",
						"overlap_kind": overlapKind,
						"derivation": "intersection of overlapping turns from different assigned speakers",
					})
			}
		}
	}
	for i := 1; i < len(turns); i++ {
		previous, current := turns[i-1], turns[i]
		previousSpeaker, _ := previous["speaker_id"].(string)
		currentSpeaker, _ := current["speaker_id"].(string)
		if previousSpeaker == "" || currentSpeaker == "" {
			start := previous["end_ms"].(int64)
			end := maxInt64(start, current["start_ms"].(int64))
			add("response_latency", start, end, []map[string]any{previous, current},
				map[string]any{"availability": "unavailable", "reason_code": "SPEAKER_UNAVAILABLE",
					"derivation": "requires adjacent turns with two assigned, different speakers"})
			continue
		}
		if previousSpeaker == currentSpeaker {
			continue
		}
		start, end := previous["end_ms"].(int64), current["start_ms"].(int64)
		if end < start {
			add("response_latency", end, start, []map[string]any{previous, current},
				map[string]any{"availability": "unavailable", "reason_code": "OVERLAPPING_TURNS",
					"derivation": "response latency is undefined for overlapping adjacent turns"})
		} else if timelineDuration, _ := timeline["duration_ms"].(int64); timelineDuration < 1_000 {
			add("response_latency", start, end, []map[string]any{previous, current},
				map[string]any{"availability": "unavailable", "reason_code": "SHORT_CLIP",
					"derivation": "response latency requires a source clip of at least 1,000 ms"})
		} else if end-start > 10_000 {
			add("response_latency", start, end, []map[string]any{previous, current},
				map[string]any{"availability": "unavailable", "reason_code": "GAP_EXCEEDS_BOUND",
					"derivation": "response latency is bounded to 10,000 ms"})
		} else {
			add("response_latency", start, end, []map[string]any{previous, current},
				map[string]any{"availability": "available", "speaker_ids": []string{previousSpeaker, currentSpeaker},
				"derivation": "gap from previous turn end to immediately following different-speaker turn start"})
		}
	}
	sort.Slice(annotations, func(i, j int) bool {
		left, right := annotations[i], annotations[j]
		if left["start_ms"].(int64) != right["start_ms"].(int64) {
			return left["start_ms"].(int64) < right["start_ms"].(int64)
		}
		if left["end_ms"].(int64) != right["end_ms"].(int64) {
			return left["end_ms"].(int64) < right["end_ms"].(int64)
		}
		if left["annotation_type"].(string) != right["annotation_type"].(string) {
			return left["annotation_type"].(string) < right["annotation_type"].(string)
		}
		return left["annotation_id"].(string) < right["annotation_id"].(string)
	})
	return annotations
}

func maxInt64(a, b int64) int64 {
	if a > b { return a }
	return b
}
func minInt64(a, b int64) int64 {
	if a < b { return a }
	return b
}

func (s *PostgresStore) GetConversationTimeline(ctx context.Context, tenantID, transcriptID string, revision *int) (map[string]any, error) {
	if !isUUID(tenantID) || !isUUID(transcriptID) {
		return nil, fmt.Errorf("tenant and transcript identifiers must be UUIDs")
	}
	if revision != nil && *revision < 1 {
		return nil, fmt.Errorf("transcript revision must be positive")
	}
	tx, err := s.beginTenant(ctx, tenantID)
	if err != nil { return nil, err }
	defer tx.Rollback(ctx)
	rows, err := tx.Query(ctx, `
		SELECT t.transcript_id::text, t.revision, t.asset_id::text, t.audio_sha256,
		       t.created_at, COALESCE(NULLIF(a.payload #>> '{media,duration_ms}', '')::bigint, 0),
		       seg.segment_id::text, seg.start_ms, seg.end_ms, seg.text, seg.speaker_id::text
		FROM transcripts AS t
		JOIN audio_assets AS a ON a.tenant_id=t.tenant_id AND a.asset_id=t.asset_id
		LEFT JOIN transcript_segments AS seg
		  ON seg.tenant_id=t.tenant_id AND seg.transcript_id=t.transcript_id AND seg.revision=t.revision
		WHERE t.tenant_id=$1::uuid AND t.transcript_id=$2::uuid
		  AND t.revision=COALESCE($3::integer, (
		      SELECT max(revision) FROM transcripts WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid
		  ))
		ORDER BY seg.start_ms ASC, seg.segment_id ASC
	`, tenantID, transcriptID, revision)
	if err != nil { return nil, err }
	defer rows.Close()
	var selectedRevision int
	var assetID, audioSHA string
	var createdAt time.Time
	var durationMS int64
	foundTranscript := false
	segments := make([]map[string]any, 0)
	for rows.Next() {
		var segmentID, text *string
		var startMS, endMS *int64
		var speakerID *string
		if err := rows.Scan(&transcriptID, &selectedRevision, &assetID, &audioSHA, &createdAt,
			&durationMS, &segmentID, &startMS, &endMS, &text, &speakerID); err != nil {
			return nil, err
		}
		foundTranscript = true
		if segmentID != nil && startMS != nil && endMS != nil && text != nil {
			segments = append(segments, map[string]any{
				"segment_id": *segmentID, "start_ms": *startMS, "end_ms": *endMS,
				"text": *text, "speaker_id": speakerID,
			})
		}
	}
	if err := rows.Err(); err != nil { return nil, err }
	if !foundTranscript { return nil, ErrNotFound }
	if durationMS < 1 { return nil, fmt.Errorf("source media duration is unavailable") }
	turns := make([]*timelineTurn, 0, len(segments))
	lastBySpeaker := map[string]*timelineTurn{}
	for _, segment := range segments {
		segmentID := segment["segment_id"].(string)
		startMS, endMS := segment["start_ms"].(int64), segment["end_ms"].(int64)
		speakerID, _ := segment["speaker_id"].(*string)
		if speakerID != nil {
			if previous := lastBySpeaker[*speakerID]; previous != nil && startMS < previous.endMS {
				if endMS > previous.endMS { previous.endMS = endMS }
				previous.segments = append(previous.segments, segmentID)
				previous.texts[segmentID] = segment["text"].(string)
				continue
			}
		}
		turn := &timelineTurn{
			id: segmentID, startMS: startMS, endMS: endMS, speakerID: speakerID,
			segments: []string{segmentID}, texts: map[string]string{segmentID: segment["text"].(string)},
		}
		turns = append(turns, turn)
		if speakerID != nil { lastBySpeaker[*speakerID] = turn }
	}
	sort.Slice(turns, func(i, j int) bool {
		if turns[i].startMS != turns[j].startMS { return turns[i].startMS < turns[j].startMS }
		return turns[i].id < turns[j].id
	})
	parents := make([]int, len(turns))
	for i := range parents { parents[i] = i }
	var find func(int) int
	find = func(i int) int {
		if parents[i] != i { parents[i] = find(parents[i]) }
		return parents[i]
	}
	union := func(a, b int) {
		ra, rb := find(a), find(b)
		if ra != rb { if ra < rb { parents[rb] = ra } else { parents[ra] = rb } }
	}
	for i, left := range turns {
		for j := i+1; j < len(turns); j++ {
			right := turns[j]
			if right.startMS >= left.endMS { break }
			if left.speakerID != nil && right.speakerID != nil && *left.speakerID != *right.speakerID {
				union(i, j)
			}
		}
	}
	groupMembers := map[int][]int{}
	for i := range turns {
		root := find(i)
		groupMembers[root] = append(groupMembers[root], i)
	}
	turnValues := make([]map[string]any, 0, len(turns))
	for i, turn := range turns {
		state := "unassigned"
		var speaker any
		if turn.speakerID != nil { state = "assigned"; speaker = *turn.speakerID }
		value := map[string]any{
			"turn_id": turn.id, "start_ms": turn.startMS, "end_ms": turn.endMS,
			"speaker_id": speaker, "speaker_state": state,
			"source_segment_ids": turn.segments, "_source_segment_texts": turn.texts,
			"overlap_group_id": nil,
		}
		if members := groupMembers[find(i)]; len(members) > 1 {
			groupID := turns[members[0]].id
			for _, member := range members[1:] { if turns[member].id < groupID { groupID = turns[member].id } }
			value["overlap_group_id"] = groupID
		}
		turnValues = append(turnValues, value)
	}
	rows.Close()
	if err := tx.Commit(ctx); err != nil { return nil, err }
	return map[string]any{
		"schema_version": "1.0.0", "conversation_id": transcriptID,
		"asset_id": assetID, "transcript_id": transcriptID,
		"transcript_revision": selectedRevision, "duration_ms": durationMS,
		"turns": turnValues,
		"provenance": map[string]any{
			"algorithm": "voxpipe.transcript-segment-turns",
			"algorithm_version": "1.0.0",
			"source_audio_sha256": audioSHA,
			"source_transcript_revision": selectedRevision,
		},
		"created_at": createdAt.UTC().Format(time.RFC3339Nano),
	}, nil
}

var _ ConversationTimelineStore = (*PostgresStore)(nil)

func (s *Server) getConversationTimeline(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeTranscriptRead)
	if !ok {
		return
	}
	transcriptID := r.PathValue("transcript_id")
	if !isUUID(transcriptID) {
		writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_ID", "transcript_id must be a UUID")
		return
	}
	transcriptID = strings.ToLower(transcriptID)
	query := r.URL.Query()
	allowed := map[string]bool{
		"revision": true, "speaker_id": true, "start_ms": true, "end_ms": true,
		"limit": true, "offset": true,
	}
	for key, values := range query {
		if !allowed[key] || len(values) != 1 {
			writeError(w, http.StatusBadRequest, "INVALID_TIMELINE_FILTER", "Timeline filters are invalid")
			return
		}
	}
	var revision *int
	if values, exists := query["revision"]; exists {
		value, err := strconv.Atoi(values[0])
		if err != nil || value < 1 {
			writeError(w, http.StatusBadRequest, "INVALID_REVISION", "revision must be a positive integer")
			return
		}
		revision = &value
	}
	speakerID := query.Get("speaker_id")
	if speakerID != "" && !isUUID(speakerID) {
		writeError(w, http.StatusBadRequest, "INVALID_SPEAKER_ID", "speaker_id must be a UUID")
		return
	}
	if speakerID != "" { speakerID = strings.ToLower(speakerID) }
	var startMS, endMS *int64
	if values, exists := query["start_ms"]; exists {
		value, err := strconv.ParseInt(values[0], 10, 64)
		if err != nil || value < 0 {
			writeError(w, http.StatusBadRequest, "INVALID_START_MS", "start_ms must be a non-negative integer")
			return
		}
		startMS = &value
	}
	if values, exists := query["end_ms"]; exists {
		value, err := strconv.ParseInt(values[0], 10, 64)
		if err != nil || value < 1 {
			writeError(w, http.StatusBadRequest, "INVALID_END_MS", "end_ms must be a positive integer")
			return
		}
		endMS = &value
	}
	if startMS != nil && endMS != nil && *endMS <= *startMS {
		writeError(w, http.StatusBadRequest, "INVALID_TIME_RANGE", "end_ms must be greater than start_ms")
		return
	}
	limit, err := parseBoundedQueryInt(query, "limit", 100, 1, 500)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_LIMIT", "limit must be between 1 and 500")
		return
	}
	offset, err := parseBoundedQueryInt(query, "offset", 0, 0, 10000)
	if err != nil {
		writeError(w, http.StatusBadRequest, "INVALID_OFFSET", "offset must be between 0 and 10000")
		return
	}
	store, supported := s.store.(ConversationTimelineStore)
	if !supported {
		writeError(w, http.StatusServiceUnavailable, "TIMELINE_NOT_AVAILABLE", "Conversation timeline is not enabled by this store")
		return
	}
	timeline, err := store.GetConversationTimeline(r.Context(), principal.TenantID, transcriptID, revision)
	if errors.Is(err, ErrNotFound) {
		writeError(w, http.StatusNotFound, "TRANSCRIPT_NOT_FOUND", "Transcript revision was not found")
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "TIMELINE_UNAVAILABLE", "Conversation timeline could not be loaded")
		return
	}
	turns, _ := timeline["turns"].([]map[string]any)
	filtered := make([]map[string]any, 0, len(turns))
	revisionValue, _ := timeline["transcript_revision"].(int)
	for _, turn := range turns {
		speaker, _ := turn["speaker_id"].(string)
		if speakerID != "" && speaker != speakerID { continue }
		turnStart, _ := turn["start_ms"].(int64)
		turnEnd, _ := turn["end_ms"].(int64)
		if startMS != nil && turnEnd <= *startMS { continue }
		if endMS != nil && turnStart >= *endMS { continue }
		value := map[string]any{
			"turn_id": turn["turn_id"], "start_ms": turnStart, "end_ms": turnEnd,
			"speaker_id": turn["speaker_id"], "speaker_state": turn["speaker_state"],
			"source_segment_ids": turn["source_segment_ids"], "overlap_group_id": turn["overlap_group_id"],
		}
		segmentIDs, _ := turn["source_segment_ids"].([]string)
		texts, _ := turn["_source_segment_texts"].(map[string]string)
		references := make([]map[string]any, 0, len(segmentIDs))
		for _, segmentID := range segmentIDs {
			if reference := evidenceReferenceForSegment(transcriptID, revisionValue, segmentID, texts[segmentID], 0); reference != nil {
				references = append(references, reference)
			}
		}
		value["evidence_references"] = references
		filtered = append(filtered, value)
	}
	total := len(filtered)
	if offset >= total {
		filtered = []map[string]any{}
	} else {
		stop := offset + limit
		if stop > total { stop = total }
		filtered = filtered[offset:stop]
	}
	if err := s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "conversation.timeline.read", "succeeded", "", map[string]any{"revision": revisionValue}); err != nil {
		writeError(w, http.StatusInternalServerError, "AUDIT_UNAVAILABLE", "The conversation timeline read could not be audited")
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"schema_version": timeline["schema_version"],
		"conversation_id": timeline["conversation_id"],
		"asset_id": timeline["asset_id"],
		"transcript_id": timeline["transcript_id"],
		"transcript_revision": revisionValue,
		"duration_ms": timeline["duration_ms"],
		"turns": filtered,
		"provenance": timeline["provenance"],
		"created_at": timeline["created_at"],
		"pagination": map[string]any{"limit": limit, "offset": offset, "total": total},
	})
}

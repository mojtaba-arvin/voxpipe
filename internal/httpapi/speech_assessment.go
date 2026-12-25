package httpapi

import (
	"context"
	"errors"
	"fmt"
	"math"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"time"
)

type assessmentWord struct { startMS, endMS int64; text string }

var englishAssessmentFillers = map[string]bool{"um":true,"uh":true,"erm":true,"er":true,"hmm":true}

func normalizeAssessmentToken(value string) string {
	return strings.Trim(strings.ToLower(value), ".,!?;:\"'()[]{}")
}

type TranscriptAssessmentStore interface {
	GetTranscriptAssessment(context.Context, string, string, *int) (map[string]any, error)
}

func (s *Server) getTranscriptAssessment(w http.ResponseWriter, r *http.Request) {
	principal, ok := s.principal(w, r, scopeTranscriptRead)
	if !ok { return }
	transcriptID := r.PathValue("transcript_id")
	if !isUUID(transcriptID) {
		writeError(w, http.StatusBadRequest, "INVALID_TRANSCRIPT_ID", "transcript_id must be a UUID")
		return
	}
	query := r.URL.Query()
	for key, values := range query {
		if (key != "revision" && key != "feature") || len(values) != 1 {
			writeError(w, http.StatusBadRequest, "INVALID_ASSESSMENT_FILTER", "Assessment filters are invalid")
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
	featureName := query.Get("feature")
	allowedFeatures := map[string]bool{
		"speaking_rate": true, "articulation_rate": true, "pause_count": true,
		"pause_duration_median": true, "pause_duration_p95": true, "filler_count": true,
		"filler_rate_per_minute": true, "repetition_candidate_count": true,
		"pronunciation_evidence": true, "disfluency_evidence": true, "prosodic_evidence": true,
	}
	if featureName != "" && !allowedFeatures[featureName] {
		writeError(w, http.StatusBadRequest, "INVALID_ASSESSMENT_FEATURE", "feature is not supported")
		return
	}
	store, supported := s.store.(TranscriptAssessmentStore)
	if !supported {
		writeError(w, http.StatusServiceUnavailable, "ASSESSMENT_NOT_AVAILABLE", "Speech assessment is not enabled by this store")
		return
	}
	source, err := store.GetTranscriptAssessment(r.Context(), principal.TenantID, transcriptID, revision)
	if errors.Is(err, ErrNotFound) {
		writeError(w, http.StatusNotFound, "TRANSCRIPT_NOT_FOUND", "Transcript revision was not found")
		return
	}
	if err != nil {
		writeError(w, http.StatusInternalServerError, "ASSESSMENT_UNAVAILABLE", "Speech assessment could not be loaded")
		return
	}
	result := deriveTranscriptAssessment(source)
	if featureName != "" {
		all, _ := result["features"].([]map[string]any)
		filtered := make([]map[string]any, 0, 1)
		for _, item := range all {
			if item["feature"] == featureName { filtered = append(filtered, item) }
		}
		result["features"] = filtered
	}
	revisionValue, _ := result["transcript_revision"].(int)
	if err := s.store.RecordAuditEvent(r.Context(), principal.TenantID, "", "", "speech.assessment.read", "succeeded", "", map[string]any{"revision": revisionValue}); err != nil {
		writeError(w, http.StatusInternalServerError, "AUDIT_UNAVAILABLE", "The assessment read could not be audited")
		return
	}
	writeJSON(w, http.StatusOK, result)
}

func deriveTranscriptAssessment(source map[string]any) map[string]any {
	words, _ := source["words"].([]map[string]any)
	durationMS := source["duration_ms"].(int64)
	transcriptID := source["transcript_id"].(string)
	revision := source["transcript_revision"].(int)
	assetID := source["asset_id"].(string)
	language := source["language"].(string)
	provider := source["provider"].(string)
	model := source["model"].(string)
	audioSHA := source["source_audio_sha256"].(string)
	generatedAt := source["generated_at"].(time.Time)
	modelVersion := source["model_version"]
	quality := "unknown"
	if value, ok := source["audio_quality"].(string); ok && (value=="acceptable" || value=="low" || value=="unknown") { quality=value }

	segmentSet := map[string]bool{}
	intervals := make([][2]int64, 0, len(words))
	confidenceTotal := 0.0
	confidenceCount := 0
	bySpeaker := map[string][][2]int64{}
	wordsBySpeaker := map[string][]assessmentWord{}
	for _, word := range words {
		segmentID, _ := word["segment_id"].(string)
		segmentSet[segmentID] = true
		start, end := word["start_ms"].(int64), word["end_ms"].(int64)
		intervals = append(intervals, [2]int64{start, end})
		if confidence, ok := word["confidence"].(float64); ok {
			confidenceTotal += confidence
			confidenceCount++
		}
		if speakerID, ok := word["speaker_id"].(string); ok && speakerID != "" {
			bySpeaker[speakerID] = append(bySpeaker[speakerID], [2]int64{start, end})
			wordText, _ := word["text"].(string)
			wordsBySpeaker[speakerID] = append(wordsBySpeaker[speakerID], assessmentWord{startMS:start,endMS:end,text:wordText})
		}
	}
	segmentIDs := make([]string, 0, len(segmentSet))
	for id := range segmentSet { segmentIDs = append(segmentIDs, id) }
	sort.Strings(segmentIDs)
	sort.Slice(intervals, func(i, j int) bool {
		if intervals[i][0] != intervals[j][0] { return intervals[i][0] < intervals[j][0] }
		return intervals[i][1] < intervals[j][1]
	})
	activeMS := int64(0)
	if len(intervals) > 0 {
		start, end := intervals[0][0], intervals[0][1]
		for _, interval := range intervals[1:] {
			if interval[0] <= end {
				if interval[1] > end { end = interval[1] }
			} else {
				activeMS += end-start
				start, end = interval[0], interval[1]
			}
		}
		activeMS += end-start
	}
	confidenceCoverage := 0.0
	var confidence any
	confidenceState := "unavailable"
	if len(words) > 0 { confidenceCoverage = float64(confidenceCount)/float64(len(words)) }
	if len(words) > 0 && confidenceCount == len(words) {
		confidence = math.Round((confidenceTotal/float64(confidenceCount))*1_000_000)/1_000_000
		confidenceState = "provider_reported_not_calibrated"
	}
	base := map[string]any{
		"schema_version": "1.0.0", "algorithm": "voxpipe.speech-assessment",
		"algorithm_version": "1.2.0", "transcript_id": transcriptID,
		"transcript_revision": revision, "asset_id": assetID, "language": language,
		"provider": provider, "model": model, "source_audio_sha256": audioSHA,
		"generated_at": generatedAt.UTC().Format(time.RFC3339Nano),
		"duration_ms": durationMS, "word_count": len(words), "audio_quality": quality,
		"source_segment_ids": segmentIDs, "confidence": confidence,
		"confidence_coverage": confidenceCoverage, "confidence_state": confidenceState,
	}
	if modelVersion != nil { base["model_version"] = modelVersion }
	configuration := map[string]any{
		"min_word_count": 3, "min_duration_ms": int64(1000),
		"min_pause_ms": int64(200), "audio_quality_state": quality,
		"english_filler_lexicon_version":"en-filler-v1","repetition_gap_max_ms":int64(500),
	}
	enoughWords := len(words) >= 3
	longEnough := durationMS >= 1000
	rateReason := ""
	if quality == "low" { rateReason = "LOW_AUDIO_QUALITY" } else if !longEnough { rateReason = "SHORT_CLIP" } else if !enoughWords { rateReason = "INSUFFICIENT_WORDS" }
	rateAvailable := enoughWords && longEnough && quality != "low"
	speakingRate := 0.0
	if rateAvailable { speakingRate = float64(len(words))*60000/float64(durationMS) }
	articulationReason := ""
	if quality=="low" { articulationReason="LOW_AUDIO_QUALITY" } else if !longEnough { articulationReason="SHORT_CLIP" } else if len(words)==0 { articulationReason="WORD_ALIGNMENT_UNAVAILABLE" } else if !enoughWords { articulationReason="INSUFFICIENT_WORDS" } else if activeMS==0 { articulationReason="NO_ACTIVE_INTERVAL" }
	articulationAvailable := rateAvailable && len(words)>0 && activeMS>0
	articulationRate := 0.0
	if articulationAvailable { articulationRate=float64(len(words))*60000/float64(activeMS) }

	pauses := make([]int64,0)
	for _, intervals := range bySpeaker {
		sort.Slice(intervals,func(i,j int)bool{return intervals[i][0]<intervals[j][0]})
		for i:=1;i<len(intervals);i++ {
			gap:=intervals[i][0]-intervals[i-1][1]
			if gap>=200 { pauses=append(pauses,gap) }
		}
	}
	sort.Slice(pauses,func(i,j int)bool{return pauses[i]<pauses[j]})
	pauseAvailable:=articulationAvailable && len(bySpeaker)>0
	pauseReason:=articulationReason
	if articulationAvailable && len(bySpeaker)==0 { pauseReason="SPEAKER_UNAVAILABLE" }
	englishSupported:=strings.EqualFold(language,"en")||strings.HasPrefix(strings.ToLower(language),"en-")
	disfluencyReason:=""
	if quality=="low" { disfluencyReason="LOW_AUDIO_QUALITY" } else if !longEnough { disfluencyReason="SHORT_CLIP" } else if len(words)==0 { disfluencyReason="WORD_ALIGNMENT_UNAVAILABLE" } else if !enoughWords { disfluencyReason="INSUFFICIENT_WORDS" } else if !englishSupported { disfluencyReason="UNSUPPORTED_LANGUAGE" }
	disfluencyAvailable:=rateAvailable&&len(words)>0&&englishSupported
	fillerCount:=0
	for _,word:=range words { if token,ok:=word["text"].(string);ok&&englishAssessmentFillers[normalizeAssessmentToken(token)] { fillerCount++ } }
	fillerRate:=0.0
	if durationMS>0 { fillerRate=float64(fillerCount)*60000/float64(durationMS) }
	repetitionCandidates:=0
	for _,speakerWords:=range wordsBySpeaker {
		sort.Slice(speakerWords,func(i,j int)bool{
			if speakerWords[i].startMS!=speakerWords[j].startMS{return speakerWords[i].startMS<speakerWords[j].startMS}
			if speakerWords[i].endMS!=speakerWords[j].endMS{return speakerWords[i].endMS<speakerWords[j].endMS}
			return speakerWords[i].text<speakerWords[j].text
		})
		for i:=1;i<len(speakerWords);i++ {
			previous,current:=speakerWords[i-1],speakerWords[i]
			if token:=normalizeAssessmentToken(previous.text);token!=""&&token==normalizeAssessmentToken(current.text)&&current.startMS-previous.endMS>=0&&current.startMS-previous.endMS<=500 { repetitionCandidates++ }
		}
	}
	repetitionAvailable:=disfluencyAvailable&&len(bySpeaker)>0
	repetitionReason:=disfluencyReason
	if disfluencyAvailable&&len(bySpeaker)==0 { repetitionReason="SPEAKER_UNAVAILABLE" }

	pauseCount:=len(pauses)
	medianPause:=int64(0)
	p95Pause:=int64(0)
	if len(pauses)>0 {
		mid:=len(pauses)/2
		if len(pauses)%2==1 { medianPause=pauses[mid] } else { medianPause=(pauses[mid-1]+pauses[mid])/2 }
		rank:=(95*len(pauses)+99)/100
		if rank<1 { rank=1 }; if rank>len(pauses) { rank=len(pauses) }
		p95Pause=pauses[rank-1]
	}
	feature:=func(name string,value any,unit,derivation,normalization string,available bool,reason string)map[string]any{
		var out any=value
		if !available { out=nil }
		result := map[string]any{
			"feature":name,"value":out,"unit":unit,
			"availability":map[bool]string{true:"available",false:"unavailable"}[available],
			"reason_code":nilIfEmpty(reason),"start_ms":int64(0),"end_ms":durationMS,
			"derivation":derivation,"normalization":normalization,
			"feature_configuration":configuration,
		}
		for key, item := range base { result[key] = item }
		result["confidence_coverage"] = confidenceCoverage
		result["confidence_state"] = confidenceState
		return result
	}
	features:=[]map[string]any{
		feature("speaking_rate",math.Round(speakingRate*1000)/1000,"words_per_minute",
			"Aligned word count divided by full source duration.","full_source_duration_minutes",rateAvailable,rateReason),
		feature("articulation_rate",math.Round(articulationRate*1000)/1000,"words_per_minute",
			"Aligned word count divided by the union of word-active intervals.","union_of_word_active_intervals_minutes",articulationAvailable,articulationReason),
		feature("pause_count",pauseCount,"count","Count same-speaker inter-word gaps >= 200 ms.","same_speaker_gap_count",pauseAvailable,pauseReason),
		feature("pause_duration_median",medianPause,"ms","Median same-speaker inter-word gap >= 200 ms.","milliseconds_without_scaling",pauseAvailable,pauseReason),
		feature("pause_duration_p95",p95Pause,"ms","Nearest-rank p95 of same-speaker inter-word gaps >= 200 ms.","nearest_rank_p95_milliseconds",pauseAvailable,pauseReason),
		feature("filler_count",fillerCount,"count","Count English lexical fillers from the versioned en-filler-v1 inventory.","lexical_token_count",disfluencyAvailable,disfluencyReason),
		feature("filler_rate_per_minute",math.Round(fillerRate*1000)/1000,"fillers_per_minute","English filler count divided by full source duration.","full_source_duration_minutes",disfluencyAvailable,disfluencyReason),
		feature("repetition_candidate_count",repetitionCandidates,"count","Count adjacent same-speaker repeated normalized tokens with a gap <= 500 ms; candidates are not intent or diagnosis.","same_speaker_adjacent_token_pairs",repetitionAvailable,repetitionReason),
		feature("pronunciation_evidence",nil,"availability","Requires phonetic alignment and a declared language-specific scoring contract.","not_applicable",false,"PHONETIC_ALIGNMENT_UNAVAILABLE"),
		feature("disfluency_evidence",nil,"availability","Supported English lexical measures are exposed separately; no composite score is produced.","not_applicable",disfluencyAvailable,disfluencyReason),
		feature("prosodic_evidence",nil,"availability","Requires declared language support and validated signal-quality/prosodic measurements.","not_applicable",false,"ACOUSTIC_FEATURES_UNAVAILABLE"),
	}
	return map[string]any{
		"schema_version":"1.0.0","algorithm":"voxpipe.speech-assessment","algorithm_version":"1.1.0",
		"transcript_id":transcriptID,"transcript_revision":revision,"asset_id":assetID,"language":language,
		"provider":provider,"model":model,"source_audio_sha256":audioSHA,
		"generated_at":generatedAt.UTC().Format(time.RFC3339Nano),
		"input_profile":map[string]any{"duration_ms":durationMS,"word_count":len(words),"audio_quality":quality,"language_capability":"word-alignment-only"},
		"feature_configuration":configuration,"features":features,
	}
}

func nilIfEmpty(value string) any {
	if value=="" { return nil }
	return value
}

func (s *PostgresStore) GetTranscriptAssessment(ctx context.Context, tenantID, transcriptID string, revision *int) (map[string]any,error) {
	if !isUUID(tenantID)||!isUUID(transcriptID) { return nil,fmt.Errorf("tenant and transcript identifiers must be UUIDs") }
	if revision!=nil&&*revision<1 { return nil,fmt.Errorf("transcript revision must be positive") }
	tx,err:=s.beginTenant(ctx,tenantID); if err!=nil{return nil,err}; defer tx.Rollback(ctx)
	rows,err:=tx.Query(ctx,`
		SELECT t.transcript_id::text,t.revision,t.asset_id::text,t.language,t.provider,t.model,
		       t.model_version,t.audio_sha256,t.generated_at,
		       COALESCE(NULLIF(a.payload #>> '{media,duration_ms}','')::bigint,0),
		       COALESCE(NULLIF(a.payload #>> '{quality,audio_quality_state}',''),'unknown'),
		       w.segment_id::text,w.start_ms,w.end_ms,w.text,w.confidence,seg.speaker_id::text
		FROM transcripts AS t
		JOIN audio_assets AS a ON a.tenant_id=t.tenant_id AND a.asset_id=t.asset_id
		LEFT JOIN transcript_words AS w
		  ON w.tenant_id=t.tenant_id AND w.transcript_id=t.transcript_id AND w.revision=t.revision
		LEFT JOIN transcript_segments AS seg
		  ON seg.tenant_id=w.tenant_id AND seg.transcript_id=w.transcript_id
		 AND seg.revision=w.revision AND seg.segment_id=w.segment_id
		WHERE t.tenant_id=$1::uuid AND t.transcript_id=$2::uuid
		  AND t.revision=COALESCE($3::integer,(
		    SELECT max(revision) FROM transcripts WHERE tenant_id=$1::uuid AND transcript_id=$2::uuid
		  ))
		ORDER BY w.start_ms ASC,w.segment_id ASC,w.word_index ASC
	`,tenantID,transcriptID,revision)
	if err!=nil{return nil,err}; defer rows.Close()
	var found bool
	var selectedID,assetID,language,provider,model,audioSHA string
	var selectedRevision int
	var modelVersion *string
	var generatedAt time.Time
	var durationMS int64
	var audioQuality string
	words:=make([]map[string]any,0)
	for rows.Next(){
		var segmentID,wordText *string
		var startMS,endMS *int64
		var confidence *float64
		var speakerID *string
		if err:=rows.Scan(&selectedID,&selectedRevision,&assetID,&language,&provider,&model,
			&modelVersion,&audioSHA,&generatedAt,&durationMS,&audioQuality,
			&segmentID,&startMS,&endMS,&wordText,&confidence,&speakerID);err!=nil{return nil,err}
		found=true
		if segmentID!=nil&&startMS!=nil&&endMS!=nil&&wordText!=nil{
			var conf any
			if confidence!=nil{conf=*confidence}
			var speaker any
			if speakerID!=nil{speaker=*speakerID}
			words=append(words,map[string]any{
				"segment_id":*segmentID,"start_ms":*startMS,"end_ms":*endMS,
				"text":*wordText,"confidence":conf,"speaker_id":speaker,
			})
		}
	}
	if err:=rows.Err();err!=nil{return nil,err}
	if !found{return nil,ErrNotFound}
	if durationMS<1{return nil,fmt.Errorf("source media duration is unavailable")}
	rows.Close()
	if err:=tx.Commit(ctx);err!=nil{return nil,err}
	return map[string]any{
		"transcript_id":selectedID,"transcript_revision":selectedRevision,"asset_id":assetID,
		"language":language,"provider":provider,"model":model,"model_version":modelVersion,
		"source_audio_sha256":audioSHA,"generated_at":generatedAt,"duration_ms":durationMS,
		"audio_quality":audioQuality,"words":words,
	},nil
}

var _ TranscriptAssessmentStore = (*PostgresStore)(nil)

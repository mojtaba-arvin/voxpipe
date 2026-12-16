package httpapi

import (
    "testing"
    "time"
)

func TestAggregateProviderRetentionStatePreservesDeletionOutcomes(t *testing.T) {
    requestA := "provider-request-a"
    requestB := "provider-request-b"
    tests := []struct {
        name string
        events []map[string]any
        want string
    }{
        {"accepted remains pending", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"accepted"}}, "pending"},
        {"pending remains pending", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"pending"}}, "pending"},
        {"succeeded requires verified receipt", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"verified_deleted"}}, "verified_deleted"},
        {"failed dominates success", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"verified_deleted"},{"provider":"example","request_reference":requestB,"data_category":"request_metadata","status":"failed"}}, "failed"},
        {"retryable remains explicit", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"retryable"}}, "retryable"},
        {"unsupported is not deleted", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"unsupported"}}, "unsupported"},
        {"separate request references are not collapsed", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"verified_deleted"},{"provider":"example","request_reference":requestB,"data_category":"audio_transcript_content","status":"pending"}}, "pending"},
        {"pending dominates retryable deterministically", []map[string]any{{"provider":"example","request_reference":requestA,"data_category":"audio_transcript_content","status":"retryable"},{"provider":"example","request_reference":requestB,"data_category":"request_metadata","status":"pending"}}, "pending"},
        {"all not required", []map[string]any{{"provider":"local","request_reference":"","data_category":"audio_transcript_content","status":"not_required"}}, "not_required"},
    }
    for _, test := range tests {
        t.Run(test.name, func(t *testing.T) {
            if got := aggregateProviderRetentionState(test.events); got != test.want {
                t.Fatalf("aggregateProviderRetentionState() = %q, want %q", got, test.want)
            }
        })
    }
}


func TestErasureResponseNeverClaimsEndToEndCompletionWhileBackupRetentionIsUnknown(t *testing.T) {
    requestedAt := "2026-12-13T00:00:00Z"
    completedAt := "2026-12-13T00:01:00Z"
    resolvedHold := map[string]any{
        "state": "not_required",
        "reason_code": "NO_APPLICABLE_HOLD",
        "evidence_source": "test_registry",
    }

    for _, providerState := range []string{"verified_deleted", "not_required", "retained_by_policy"} {
        t.Run(providerState, func(t *testing.T) {
            result := erasureResponse(
                "erasure-id",
                "session-id",
                "completed",
                &requestedAt,
                &completedAt,
                1,
                "",
                []map[string]any{},
                providerState,
                resolvedHold,
                resolvedHold,
            )
            if result["local_state"] != "completed" {
                t.Fatalf("local_state = %v, want completed", result["local_state"])
            }
            if result["end_to_end_state"] != "retention_exception" {
                t.Fatalf("end_to_end_state = %v, want retention_exception", result["end_to_end_state"])
            }
            backup, ok := result["backup_retention"].(map[string]any)
            if !ok {
                t.Fatalf("backup_retention has unexpected type: %T", result["backup_retention"])
            }
            if backup["state"] != "unknown" {
                t.Fatalf("backup_retention.state = %v, want unknown", backup["state"])
            }
            if backup["reason_code"] != "NO_CONFIGURED_BACKUP_EXPIRY_POLICY" {
                t.Fatalf("backup_retention.reason_code = %v", backup["reason_code"])
            }
        })
    }
}


func TestFormatErasureTimestampUsesRFC3339UTC(t *testing.T) {
    value := time.Date(2026, 12, 16, 12, 34, 56, 123456789, time.FixedZone("UTC+02", 2*60*60))
    formatted := formatErasureTimestamp(&value)
    if formatted == nil {
        t.Fatal("timestamp unexpectedly nil")
    }
    parsed, err := time.Parse(time.RFC3339Nano, *formatted)
    if err != nil {
        t.Fatalf("erasure timestamp is not RFC3339: %q: %v", *formatted, err)
    }
    if !parsed.Equal(value.UTC()) {
        t.Fatalf("timestamp changed instant: got %s want %s", parsed, value.UTC())
    }
    if formatErasureTimestamp(nil) != nil {
        t.Fatal("nil completion timestamp must remain nil")
    }
}

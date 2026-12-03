package httpapi

import "testing"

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

-- Add explicit provider deletion acknowledgement and retryable states.
-- These remain distinct from verified_deleted: acceptance is not a deletion receipt.
ALTER TABLE ingestion_provider_retention_events
    DROP CONSTRAINT ingestion_provider_retention_events_status_check;

ALTER TABLE ingestion_provider_retention_events
    ADD CONSTRAINT ingestion_provider_retention_events_status_check
    CHECK (status IN (
        'not_required',
        'policy_opt_out_requested',
        'accepted',
        'pending',
        'retryable',
        'verified_deleted',
        'failed',
        'unsupported',
        'retained_by_policy'
    ));

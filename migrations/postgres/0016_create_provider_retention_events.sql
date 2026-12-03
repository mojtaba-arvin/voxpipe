-- Immutable provider-retention evidence. No transcript, audio or raw vendor payload is stored here.
-- This ledger deliberately has no FK to assets/transcripts so the provider reference
-- and retention exception survive verified local erasure.
CREATE TABLE ingestion_provider_retention_events (
    event_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    asset_id UUID NOT NULL,
    transcript_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    provider TEXT NOT NULL CHECK (length(provider) BETWEEN 1 AND 128),
    provider_request_id TEXT CHECK (
        provider_request_id IS NULL OR length(provider_request_id) BETWEEN 1 AND 256
    ),
    data_category TEXT NOT NULL CHECK (data_category IN (
        'audio_transcript_content',
        'request_metadata',
        'summarized_usage',
        'external_provider_data',
        'all_provider_data'
    )),
    status TEXT NOT NULL CHECK (status IN (
        'not_required',
        'policy_opt_out_requested',
        'pending',
        'verified_deleted',
        'failed',
        'unsupported',
        'retained_by_policy'
    )),
    reason_code TEXT NOT NULL CHECK (reason_code ~ '^[A-Z0-9_]{1,96}$'),
    evidence_source TEXT NOT NULL CHECK (length(evidence_source) BETWEEN 1 AND 512),
    review_after TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_provider_retention_tenant_asset
    ON ingestion_provider_retention_events (tenant_id, asset_id, created_at DESC);

CREATE UNIQUE INDEX uq_provider_retention_request_category
    ON ingestion_provider_retention_events (tenant_id, provider, provider_request_id, data_category, status)
    WHERE provider_request_id IS NOT NULL;

CREATE INDEX idx_provider_retention_tenant_transcript
    ON ingestion_provider_retention_events (tenant_id, transcript_id, revision, created_at DESC);

ALTER TABLE ingestion_provider_retention_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_provider_retention_events FORCE ROW LEVEL SECURITY;
CREATE POLICY ingestion_provider_retention_tenant_isolation
    ON ingestion_provider_retention_events
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        EXECUTE 'GRANT SELECT, INSERT ON ingestion_provider_retention_events TO voxpipe_app';
    END IF;
END $$;

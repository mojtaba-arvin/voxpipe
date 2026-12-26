-- Tenant-scoped retrieval reads the latest completed extraction for each immutable source revision.
CREATE INDEX IF NOT EXISTS idx_structured_extractions_latest_source
    ON structured_extractions (
        tenant_id, transcript_id, transcript_revision, created_at DESC, extraction_id DESC
    );

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        GRANT SELECT ON structured_extractions TO voxpipe_app;
        GRANT SELECT ON retrieval_index_generations,
            retrieval_index_generation_segments,
            retrieval_index_active_generations TO voxpipe_app;
    END IF;
END;
$$;

-- Tenant-scoped minute buckets bound evidence excerpt extraction before object reads.
CREATE TABLE evidence_excerpt_request_buckets (
    tenant_id uuid NOT NULL,
    window_start timestamptz NOT NULL,
    request_count integer NOT NULL CHECK (request_count >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, window_start)
);

CREATE INDEX evidence_excerpt_request_buckets_window_idx
    ON evidence_excerpt_request_buckets (window_start);

ALTER TABLE evidence_excerpt_request_buckets ENABLE ROW LEVEL SECURITY;
ALTER TABLE evidence_excerpt_request_buckets FORCE ROW LEVEL SECURITY;

CREATE POLICY evidence_excerpt_request_buckets_tenant_isolation
    ON evidence_excerpt_request_buckets
    USING (tenant_id = current_setting('voxpipe.tenant_id', true)::uuid)
    WITH CHECK (tenant_id = current_setting('voxpipe.tenant_id', true)::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON evidence_excerpt_request_buckets TO voxpipe_app;

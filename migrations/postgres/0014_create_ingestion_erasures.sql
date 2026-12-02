-- Durable, tenant-scoped erasure requests. Active media and every derived
-- transcript/index row are removed by the reconciler before state becomes completed.
CREATE TABLE ingestion_erasures (
    erasure_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    session_id UUID NOT NULL,
    asset_id UUID NOT NULL,
    idempotency_key TEXT NOT NULL CHECK (length(idempotency_key) BETWEEN 16 AND 128),
    state TEXT NOT NULL CHECK (state IN ('accepted', 'processing', 'completed', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_owner UUID,
    lease_expires_at TIMESTAMPTZ,
    last_error_code TEXT CHECK (last_error_code IS NULL OR last_error_code ~ '^[A-Z0-9_]{1,64}$'),
    requested_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    CONSTRAINT uq_ingestion_erasures_tenant_session UNIQUE (tenant_id, session_id),
    CONSTRAINT uq_ingestion_erasures_tenant_idempotency UNIQUE (tenant_id, idempotency_key),
    CONSTRAINT fk_ingestion_erasures_session
        FOREIGN KEY (tenant_id, session_id)
        REFERENCES ingestion_sessions (tenant_id, session_id),
    CONSTRAINT ck_ingestion_erasures_lease
        CHECK ((state = 'processing') = (lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)),
    CONSTRAINT ck_ingestion_erasures_completion
        CHECK ((state = 'completed') = (completed_at IS NOT NULL))
);

CREATE INDEX idx_ingestion_erasures_claim
    ON ingestion_erasures (tenant_id, state, lease_expires_at, requested_at);

ALTER TABLE ingestion_erasures ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_erasures FORCE ROW LEVEL SECURITY;
CREATE POLICY ingestion_erasures_tenant_isolation ON ingestion_erasures
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

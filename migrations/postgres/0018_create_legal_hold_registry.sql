-- Tenant-scoped legal holds are durable governance records, not deletion receipts.
-- Sensitive legal references stay in the registry and are never copied to audit events
-- or ordinary erasure responses. Expiry is derived from expires_at; rows are retained.
CREATE TABLE legal_holds (
    hold_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('tenant', 'asset', 'session')),
    scope_id UUID,
    data_categories TEXT[] NOT NULL CHECK (
        cardinality(data_categories) > 0
        AND data_categories <@ ARRAY[
            'audio_transcript_content',
            'request_metadata',
            'summarized_usage',
            'external_provider_data',
            'all_provider_data'
        ]::text[]
    ),
    reason_reference TEXT NOT NULL CHECK (length(reason_reference) BETWEEN 1 AND 256),
    owner_actor_ref TEXT NOT NULL CHECK (owner_actor_ref ~ '^[a-f0-9]{64}$'),
    registered_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    review_after TIMESTAMPTZ NOT NULL,
    reviewed_at TIMESTAMPTZ,
    reviewed_by_actor_ref TEXT CHECK (
        reviewed_by_actor_ref IS NULL OR reviewed_by_actor_ref ~ '^[a-f0-9]{64}$'
    ),
    expires_at TIMESTAMPTZ,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'released')),
    released_by_actor_ref TEXT CHECK (
        released_by_actor_ref IS NULL OR released_by_actor_ref ~ '^[a-f0-9]{64}$'
    ),
    released_at TIMESTAMPTZ,
    release_reason_code TEXT CHECK (
        release_reason_code IS NULL OR release_reason_code ~ '^[A-Z0-9_]{1,64}$'
    ),
    CONSTRAINT ck_legal_hold_scope CHECK (
        (scope_type = 'tenant' AND scope_id IS NULL)
        OR (scope_type IN ('asset', 'session') AND scope_id IS NOT NULL)
    ),
    CONSTRAINT ck_legal_hold_expiry CHECK (
        expires_at IS NULL OR expires_at > registered_at
    ),
    CONSTRAINT ck_legal_hold_review_window CHECK (
        expires_at IS NULL OR review_after <= expires_at
    ),
    CONSTRAINT ck_legal_hold_release CHECK (
        (status = 'released'
            AND released_at IS NOT NULL
            AND released_by_actor_ref IS NOT NULL
            AND release_reason_code IS NOT NULL)
        OR
        (status = 'active'
            AND released_at IS NULL
            AND released_by_actor_ref IS NULL
            AND release_reason_code IS NULL)
    ),
    CONSTRAINT uq_legal_holds_tenant_id UNIQUE (tenant_id, hold_id)
);

CREATE INDEX idx_legal_holds_tenant_scope
    ON legal_holds (tenant_id, scope_type, scope_id, registered_at DESC);
CREATE INDEX idx_legal_holds_tenant_active_expiry
    ON legal_holds (tenant_id, expires_at, review_after)
    WHERE status = 'active';

-- This event ledger intentionally contains only opaque actor references and
-- bounded lifecycle metadata. It never stores the legal reason/reference.
CREATE TABLE legal_hold_events (
    event_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    hold_id UUID NOT NULL,
    event_type TEXT NOT NULL CHECK (event_type IN ('registered', 'reviewed', 'released')),
    actor_ref TEXT NOT NULL CHECK (actor_ref ~ '^[a-f0-9]{64}$'),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (
        jsonb_typeof(metadata) = 'object'
        AND metadata - ARRAY['scope_type', 'category_count', 'review_after', 'expires_at', 'release_reason_code']::text[] = '{}'::jsonb
    ),
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fk_legal_hold_events_tenant_hold
        FOREIGN KEY (tenant_id, hold_id) REFERENCES legal_holds (tenant_id, hold_id)
);

CREATE INDEX idx_legal_hold_events_tenant_hold
    ON legal_hold_events (tenant_id, hold_id, occurred_at ASC);

ALTER TABLE legal_holds ENABLE ROW LEVEL SECURITY;
ALTER TABLE legal_holds FORCE ROW LEVEL SECURITY;
CREATE POLICY legal_holds_tenant_isolation ON legal_holds
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE legal_hold_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE legal_hold_events FORCE ROW LEVEL SECURITY;
CREATE POLICY legal_hold_events_tenant_isolation ON legal_hold_events
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        EXECUTE 'GRANT SELECT, INSERT ON legal_holds TO voxpipe_app';
        EXECUTE 'GRANT UPDATE (review_after, reviewed_at, reviewed_by_actor_ref, status, released_by_actor_ref, released_at, release_reason_code) ON legal_holds TO voxpipe_app';
        EXECUTE 'GRANT SELECT, INSERT ON legal_hold_events TO voxpipe_app';
        EXECUTE 'REVOKE UPDATE, DELETE, TRUNCATE ON legal_hold_events FROM voxpipe_app';
        EXECUTE 'REVOKE DELETE, TRUNCATE ON legal_holds FROM voxpipe_app';
    END IF;
END $$;

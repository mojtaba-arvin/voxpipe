CREATE TABLE webhook_subscriptions (
    subscription_id UUID PRIMARY KEY,
    tenant_id UUID NOT NULL,
    endpoint_url TEXT NOT NULL CHECK (length(endpoint_url) BETWEEN 1 AND 2048),
    event_types TEXT[] NOT NULL CHECK (cardinality(event_types) BETWEEN 1 AND 10),
    enabled BOOLEAN NOT NULL DEFAULT true,
    key_id TEXT NOT NULL CHECK (length(key_id) BETWEEN 1 AND 128),
    secret_ciphertext BYTEA NOT NULL,
    secret_nonce BYTEA NOT NULL,
    previous_key_id TEXT,
    previous_secret_ciphertext BYTEA,
    previous_secret_nonce BYTEA,
    previous_valid_until TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    disabled_at TIMESTAMPTZ,
    deleted_at TIMESTAMPTZ,
    CONSTRAINT webhook_previous_key_complete CHECK (
        (previous_key_id IS NULL AND previous_secret_ciphertext IS NULL
            AND previous_secret_nonce IS NULL AND previous_valid_until IS NULL)
        OR
        (previous_key_id IS NOT NULL AND previous_secret_ciphertext IS NOT NULL
            AND previous_secret_nonce IS NOT NULL AND previous_valid_until IS NOT NULL)
    )
);

CREATE INDEX idx_webhook_subscriptions_tenant_active
    ON webhook_subscriptions (tenant_id, created_at DESC)
    WHERE deleted_at IS NULL;

CREATE INDEX idx_webhook_subscriptions_tenant_enabled
    ON webhook_subscriptions (tenant_id, enabled)
    WHERE deleted_at IS NULL;

ALTER TABLE webhook_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_subscriptions FORCE ROW LEVEL SECURITY;
CREATE POLICY webhook_subscriptions_tenant_isolation ON webhook_subscriptions
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        GRANT SELECT, INSERT, UPDATE ON webhook_subscriptions TO voxpipe_app;
        GRANT SELECT ON ingestion_audit_events TO voxpipe_app;
    END IF;
END;
$$;

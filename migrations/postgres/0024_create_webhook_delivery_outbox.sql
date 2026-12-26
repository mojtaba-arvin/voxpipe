-- Durable, tenant-scoped webhook outbox and immutable attempt history.
CREATE UNIQUE INDEX IF NOT EXISTS idx_webhook_subscriptions_tenant_subscription
    ON webhook_subscriptions (tenant_id, subscription_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ingestion_audit_events_tenant_event
    ON ingestion_audit_events (tenant_id, event_id);

CREATE TABLE webhook_deliveries (
    delivery_id UUID NOT NULL DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    subscription_id UUID NOT NULL,
    event_id UUID NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending'
        CHECK (state IN ('pending', 'leased', 'succeeded', 'dead_letter', 'cancelled')),
    cycle_number INTEGER NOT NULL DEFAULT 1 CHECK (cycle_number >= 1),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 8 CHECK (max_attempts BETWEEN 1 AND 20),
    replay_count INTEGER NOT NULL DEFAULT 0 CHECK (replay_count >= 0),
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    lease_owner UUID,
    lease_expires_at TIMESTAMPTZ,
    last_http_status INTEGER CHECK (last_http_status IS NULL OR last_http_status BETWEEN 100 AND 599),
    last_error_code TEXT CHECK (last_error_code IS NULL OR last_error_code ~ '^[A-Z0-9_]{1,64}$'),
    last_attempt_at TIMESTAMPTZ,
    delivered_at TIMESTAMPTZ,
    dead_lettered_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, delivery_id),
    UNIQUE (tenant_id, subscription_id, event_id),
    CONSTRAINT webhook_delivery_subscription_tenant_fk
        FOREIGN KEY (tenant_id, subscription_id)
        REFERENCES webhook_subscriptions (tenant_id, subscription_id),
    CONSTRAINT webhook_delivery_event_tenant_fk
        FOREIGN KEY (tenant_id, event_id)
        REFERENCES ingestion_audit_events (tenant_id, event_id),
    CONSTRAINT webhook_delivery_lease_consistency CHECK (
        (state = 'leased' AND lease_owner IS NOT NULL AND lease_expires_at IS NOT NULL)
        OR (state <> 'leased' AND lease_owner IS NULL AND lease_expires_at IS NULL)
    ),
    CONSTRAINT webhook_delivery_terminal_timestamps CHECK (
        (state <> 'succeeded' OR delivered_at IS NOT NULL)
        AND (state <> 'dead_letter' OR dead_lettered_at IS NOT NULL)
        AND (state <> 'cancelled' OR cancelled_at IS NOT NULL)
    ),
    CONSTRAINT webhook_delivery_attempt_budget CHECK (attempt_count <= max_attempts)
);

CREATE INDEX idx_webhook_deliveries_tenant_pending
    ON webhook_deliveries (tenant_id, next_attempt_at, created_at, delivery_id)
    WHERE state = 'pending';
CREATE INDEX idx_webhook_deliveries_tenant_leased
    ON webhook_deliveries (tenant_id, lease_expires_at)
    WHERE state = 'leased';
CREATE INDEX idx_webhook_deliveries_tenant_subscription
    ON webhook_deliveries (tenant_id, subscription_id, created_at DESC, delivery_id DESC);
CREATE INDEX idx_webhook_deliveries_tenant_dead_letter
    ON webhook_deliveries (tenant_id, dead_lettered_at DESC)
    WHERE state = 'dead_letter';

CREATE TABLE webhook_delivery_attempts (
    attempt_id UUID NOT NULL DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL,
    delivery_id UUID NOT NULL,
    cycle_number INTEGER NOT NULL CHECK (cycle_number >= 1),
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    worker_id UUID NOT NULL,
    state TEXT NOT NULL
        CHECK (state IN ('started', 'succeeded', 'retry_scheduled', 'dead_lettered', 'lease_expired', 'cancelled')),
    http_status INTEGER CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599),
    error_code TEXT CHECK (error_code IS NULL OR error_code ~ '^[A-Z0-9_]{1,64}$'),
    retry_after_seconds INTEGER CHECK (retry_after_seconds IS NULL OR retry_after_seconds BETWEEN 0 AND 3600),
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (tenant_id, attempt_id),
    UNIQUE (tenant_id, delivery_id, cycle_number, attempt_number),
    FOREIGN KEY (tenant_id, delivery_id)
        REFERENCES webhook_deliveries (tenant_id, delivery_id) ON DELETE CASCADE,
    CHECK (
        (state = 'started' AND completed_at IS NULL)
        OR (state <> 'started' AND completed_at IS NOT NULL)
    )
);

CREATE INDEX idx_webhook_delivery_attempts_tenant_delivery
    ON webhook_delivery_attempts (tenant_id, delivery_id, cycle_number, attempt_number);

ALTER TABLE webhook_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_deliveries FORCE ROW LEVEL SECURITY;
CREATE POLICY webhook_deliveries_tenant_isolation ON webhook_deliveries
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE webhook_delivery_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_delivery_attempts FORCE ROW LEVEL SECURITY;
CREATE POLICY webhook_delivery_attempts_tenant_isolation ON webhook_delivery_attempts
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON webhook_deliveries TO voxpipe_app;
        GRANT SELECT, INSERT, UPDATE ON webhook_delivery_attempts TO voxpipe_app;
    END IF;
END;
$$;

-- A held erasure is durable but not retryable while an applicable legal hold
-- remains active. Release/expiry makes it claimable without consuming retry budget.
ALTER TABLE ingestion_erasures
    DROP CONSTRAINT ingestion_erasures_state_check;

ALTER TABLE ingestion_erasures
    ADD CONSTRAINT ck_ingestion_erasures_state
    CHECK (state IN ('accepted', 'processing', 'held', 'completed', 'failed'));

CREATE INDEX idx_ingestion_erasures_held
    ON ingestion_erasures (tenant_id, requested_at)
    WHERE state = 'held';

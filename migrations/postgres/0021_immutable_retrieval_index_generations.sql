-- Immutable, transcript-scoped retrieval generations.
-- A generation is built and validated off to the side, then atomically becomes
-- the active generation for one tenant/transcript revision. Source erasure or
-- mutation invalidates the affected generation before cascading vector rows.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE retrieval_index_generations (
    tenant_id UUID NOT NULL,
    generation_id UUID NOT NULL,
    transcript_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    source_snapshot_sha256 CHAR(64) NOT NULL CHECK (source_snapshot_sha256 ~ '^[a-f0-9]{64}$'),
    identity_sha256 CHAR(64) NOT NULL CHECK (identity_sha256 ~ '^[a-f0-9]{64}$'),
    embedding_provider TEXT NOT NULL CHECK (length(embedding_provider) BETWEEN 1 AND 64),
    embedding_model TEXT NOT NULL CHECK (length(embedding_model) BETWEEN 1 AND 128),
    embedding_version TEXT NOT NULL CHECK (length(embedding_version) BETWEEN 1 AND 128),
    schema_version TEXT NOT NULL CHECK (length(schema_version) BETWEEN 1 AND 32),
    config_sha256 CHAR(64) NOT NULL CHECK (config_sha256 ~ '^[a-f0-9]{64}$'),
    expected_segment_count INTEGER NOT NULL CHECK (expected_segment_count >= 1),
    state TEXT NOT NULL CHECK (state IN ('building', 'validated', 'active', 'retired', 'invalidated', 'failed', 'erased')),
    previous_generation_id UUID,
    failure_code TEXT CHECK (failure_code IS NULL OR failure_code ~ '^[A-Z0-9_]{1,64}
    validated_at TIMESTAMPTZ,
    activated_at TIMESTAMPTZ,
    retired_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, generation_id),
    UNIQUE (tenant_id, generation_id, transcript_id),
    CONSTRAINT fk_retrieval_generation_previous
        FOREIGN KEY (tenant_id, previous_generation_id)
        REFERENCES retrieval_index_generations (tenant_id, generation_id)
);

CREATE INDEX idx_retrieval_generations_transcript_history
    ON retrieval_index_generations (tenant_id, transcript_id, revision DESC, created_at DESC);
CREATE INDEX idx_retrieval_generations_identity
    ON retrieval_index_generations (tenant_id, identity_sha256);

CREATE TABLE retrieval_index_generation_segments (
    tenant_id UUID NOT NULL,
    generation_id UUID NOT NULL,
    transcript_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    segment_id UUID NOT NULL,
    embedding vector(384) NOT NULL,
    source_text_sha256 CHAR(64) NOT NULL CHECK (source_text_sha256 ~ '^[a-f0-9]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, generation_id, transcript_id, revision, segment_id),
    CONSTRAINT fk_retrieval_generation_segment_generation
        FOREIGN KEY (tenant_id, generation_id, transcript_id)
        REFERENCES retrieval_index_generations (tenant_id, generation_id, transcript_id) ON DELETE CASCADE,
    CONSTRAINT fk_retrieval_generation_segment_source
        FOREIGN KEY (tenant_id, transcript_id, revision, segment_id)
        REFERENCES transcript_segments (tenant_id, transcript_id, revision, segment_id) ON DELETE CASCADE
);

CREATE INDEX idx_retrieval_generation_segments_hnsw
    ON retrieval_index_generation_segments USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
CREATE INDEX idx_retrieval_generation_segments_generation
    ON retrieval_index_generation_segments (tenant_id, generation_id, transcript_id, revision);

CREATE TABLE retrieval_index_active_generations (
    tenant_id UUID NOT NULL,
    transcript_id UUID NOT NULL,
    generation_id UUID NOT NULL,
    activated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, transcript_id),
    CONSTRAINT fk_retrieval_active_generation
        FOREIGN KEY (tenant_id, generation_id, transcript_id)
        REFERENCES retrieval_index_generations (tenant_id, generation_id, transcript_id) ON DELETE CASCADE
);

CREATE INDEX idx_retrieval_active_generation_id
    ON retrieval_index_active_generations (tenant_id, generation_id);

-- Preserve existing indexed data as immutable legacy generations. The newest
-- revision/model-version per tenant/transcript becomes active; older generations
-- remain retired and available for explicit rollback while their source exists.
WITH grouped AS (
    SELECT
        e.tenant_id,
        e.transcript_id,
        e.revision,
        e.embedding_model,
        e.embedding_version,
        encode(digest(string_agg(
            e.segment_id::text || ':' || s.start_ms::text || ':' || s.end_ms::text || ':' ||
            coalesce(s.speaker_id::text, '') || ':' || e.source_text_sha256,
            E'\n' ORDER BY e.segment_id
        ), 'sha256'), 'hex') AS source_snapshot_sha256,
        count(*)::integer AS expected_segment_count,
        max(e.updated_at) AS latest_updated_at
    FROM transcript_segment_embeddings AS e
    JOIN transcript_segments AS s
      ON s.tenant_id=e.tenant_id AND s.transcript_id=e.transcript_id
     AND s.revision=e.revision AND s.segment_id=e.segment_id
    GROUP BY e.tenant_id, e.transcript_id, e.revision, e.embedding_model, e.embedding_version
    HAVING count(*) = (
        SELECT count(*)
        FROM transcript_segments AS expected
        WHERE expected.tenant_id=e.tenant_id
          AND expected.transcript_id=e.transcript_id
          AND expected.revision=e.revision
    )
), ranked AS (
    SELECT grouped.*,
        row_number() OVER (
            PARTITION BY tenant_id, transcript_id
            ORDER BY revision DESC, latest_updated_at DESC, embedding_model, embedding_version
        ) AS active_rank
    FROM grouped
)
INSERT INTO retrieval_index_generations (
    tenant_id, generation_id, transcript_id, revision,
    source_snapshot_sha256, identity_sha256, embedding_provider, embedding_model, embedding_version,
    schema_version, config_sha256, expected_segment_count, state
)
SELECT
    tenant_id,
    gen_random_uuid(),
    transcript_id,
    revision,
    source_snapshot_sha256,
    encode(digest(
        transcript_id::text || '|' || revision::text || '|' || source_snapshot_sha256 || '|' ||
        'local-sentence-transformers|' || embedding_model || '|' || embedding_version || '|1.0.0|'
        encode(digest('legacy-index-config-v1', 'sha256'), 'hex'),
        'sha256'
    ), 'hex'),
    'local-sentence-transformers',
    embedding_model,
    embedding_version,
    '1.0.0',
    encode(digest('legacy-index-config-v1', 'sha256'), 'hex'),
    expected_segment_count,
    CASE WHEN active_rank=1 THEN 'active' ELSE 'retired' END
FROM ranked;

INSERT INTO retrieval_index_generation_segments (
    tenant_id, generation_id, transcript_id, revision, segment_id, embedding, source_text_sha256
)
SELECT
    g.tenant_id, g.generation_id, e.transcript_id, e.revision, e.segment_id, e.embedding, e.source_text_sha256
FROM retrieval_index_generations AS g
JOIN transcript_segment_embeddings AS e
  ON e.tenant_id=g.tenant_id AND e.transcript_id=g.transcript_id AND e.revision=g.revision
 AND e.embedding_model=g.embedding_model AND e.embedding_version=g.embedding_version;

INSERT INTO retrieval_index_active_generations (tenant_id, transcript_id, generation_id)
SELECT tenant_id, transcript_id, generation_id
FROM retrieval_index_generations
WHERE state='active';

ALTER TABLE retrieval_index_generations ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrieval_index_generations FORCE ROW LEVEL SECURITY;
CREATE POLICY retrieval_index_generations_tenant_isolation ON retrieval_index_generations
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE retrieval_index_generation_segments ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrieval_index_generation_segments FORCE ROW LEVEL SECURITY;
CREATE POLICY retrieval_index_generation_segments_tenant_isolation ON retrieval_index_generation_segments
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE retrieval_index_active_generations ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrieval_index_active_generations FORCE ROW LEVEL SECURITY;
CREATE POLICY retrieval_index_active_generations_tenant_isolation ON retrieval_index_active_generations
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

CREATE OR REPLACE FUNCTION voxpipe_invalidate_retrieval_generations_for_segment()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE retrieval_index_generations AS g
       SET state='invalidated', retired_at=coalesce(retired_at, now()), updated_at=now()
     WHERE g.tenant_id=OLD.tenant_id
       AND g.generation_id IN (
           SELECT s.generation_id
           FROM retrieval_index_generation_segments AS s
           WHERE s.tenant_id=OLD.tenant_id
             AND s.transcript_id=OLD.transcript_id
             AND s.revision=OLD.revision
             AND s.segment_id=OLD.segment_id
       );
    DELETE FROM retrieval_index_active_generations AS a
     WHERE a.tenant_id=OLD.tenant_id
       AND a.transcript_id=OLD.transcript_id
       AND a.generation_id IN (
           SELECT s.generation_id
           FROM retrieval_index_generation_segments AS s
           WHERE s.tenant_id=OLD.tenant_id
             AND s.transcript_id=OLD.transcript_id
             AND s.revision=OLD.revision
             AND s.segment_id=OLD.segment_id
       );
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$;

CREATE TRIGGER invalidate_retrieval_generation_before_segment_delete
BEFORE DELETE ON transcript_segments
FOR EACH ROW EXECUTE FUNCTION voxpipe_invalidate_retrieval_generations_for_segment();

CREATE TRIGGER invalidate_retrieval_generation_before_segment_update
BEFORE UPDATE OF start_ms, end_ms, speaker_id, text ON transcript_segments
FOR EACH ROW
WHEN (
    OLD.start_ms IS DISTINCT FROM NEW.start_ms OR
    OLD.end_ms IS DISTINCT FROM NEW.end_ms OR
    OLD.speaker_id IS DISTINCT FROM NEW.speaker_id OR
    OLD.text IS DISTINCT FROM NEW.text
)
EXECUTE FUNCTION voxpipe_invalidate_retrieval_generations_for_segment();
),
    resource_metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(resource_metadata)='object'),
    quality_metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(quality_metadata)='object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    validated_at TIMESTAMPTZ,
    activated_at TIMESTAMPTZ,
    retired_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, generation_id),
    UNIQUE (tenant_id, generation_id, transcript_id),
    CONSTRAINT fk_retrieval_generation_previous
        FOREIGN KEY (tenant_id, previous_generation_id)
        REFERENCES retrieval_index_generations (tenant_id, generation_id)
);

CREATE INDEX idx_retrieval_generations_transcript_history
    ON retrieval_index_generations (tenant_id, transcript_id, revision DESC, created_at DESC);
CREATE INDEX idx_retrieval_generations_identity
    ON retrieval_index_generations (tenant_id, identity_sha256);

CREATE TABLE retrieval_index_generation_segments (
    tenant_id UUID NOT NULL,
    generation_id UUID NOT NULL,
    transcript_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    segment_id UUID NOT NULL,
    embedding vector(384) NOT NULL,
    source_text_sha256 CHAR(64) NOT NULL CHECK (source_text_sha256 ~ '^[a-f0-9]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, generation_id, transcript_id, revision, segment_id),
    CONSTRAINT fk_retrieval_generation_segment_generation
        FOREIGN KEY (tenant_id, generation_id, transcript_id)
        REFERENCES retrieval_index_generations (tenant_id, generation_id, transcript_id) ON DELETE CASCADE,
    CONSTRAINT fk_retrieval_generation_segment_source
        FOREIGN KEY (tenant_id, transcript_id, revision, segment_id)
        REFERENCES transcript_segments (tenant_id, transcript_id, revision, segment_id) ON DELETE CASCADE
);

CREATE INDEX idx_retrieval_generation_segments_hnsw
    ON retrieval_index_generation_segments USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
CREATE INDEX idx_retrieval_generation_segments_generation
    ON retrieval_index_generation_segments (tenant_id, generation_id, transcript_id, revision);

CREATE TABLE retrieval_index_active_generations (
    tenant_id UUID NOT NULL,
    transcript_id UUID NOT NULL,
    generation_id UUID NOT NULL,
    activated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, transcript_id),
    CONSTRAINT fk_retrieval_active_generation
        FOREIGN KEY (tenant_id, generation_id, transcript_id)
        REFERENCES retrieval_index_generations (tenant_id, generation_id, transcript_id) ON DELETE CASCADE
);

CREATE INDEX idx_retrieval_active_generation_id
    ON retrieval_index_active_generations (tenant_id, generation_id);

-- Preserve existing indexed data as immutable legacy generations. The newest
-- revision/model-version per tenant/transcript becomes active; older generations
-- remain retired and available for explicit rollback while their source exists.
WITH grouped AS (
    SELECT
        e.tenant_id,
        e.transcript_id,
        e.revision,
        e.embedding_model,
        e.embedding_version,
        encode(digest(string_agg(
            e.segment_id::text || ':' || s.start_ms::text || ':' || s.end_ms::text || ':' ||
            coalesce(s.speaker_id::text, '') || ':' || e.source_text_sha256,
            E'\n' ORDER BY e.segment_id
        ), 'sha256'), 'hex') AS source_snapshot_sha256,
        count(*)::integer AS expected_segment_count,
        max(e.updated_at) AS latest_updated_at
    FROM transcript_segment_embeddings AS e
    JOIN transcript_segments AS s
      ON s.tenant_id=e.tenant_id AND s.transcript_id=e.transcript_id
     AND s.revision=e.revision AND s.segment_id=e.segment_id
    GROUP BY e.tenant_id, e.transcript_id, e.revision, e.embedding_model, e.embedding_version
    HAVING count(*) = (
        SELECT count(*)
        FROM transcript_segments AS expected
        WHERE expected.tenant_id=e.tenant_id
          AND expected.transcript_id=e.transcript_id
          AND expected.revision=e.revision
    )
), ranked AS (
    SELECT grouped.*,
        row_number() OVER (
            PARTITION BY tenant_id, transcript_id
            ORDER BY revision DESC, latest_updated_at DESC, embedding_model, embedding_version
        ) AS active_rank
    FROM grouped
)
INSERT INTO retrieval_index_generations (
    tenant_id, generation_id, transcript_id, revision,
    source_snapshot_sha256, identity_sha256, embedding_model, embedding_version,
    schema_version, config_sha256, expected_segment_count, state
)
SELECT
    tenant_id,
    gen_random_uuid(),
    transcript_id,
    revision,
    source_snapshot_sha256,
    encode(digest(
        transcript_id::text || '|' || revision::text || '|' || source_snapshot_sha256 || '|' ||
        embedding_model || '|' || embedding_version || '|1.0.0|' ||
        encode(digest('legacy-index-config-v1', 'sha256'), 'hex'),
        'sha256'
    ), 'hex'),
    embedding_model,
    embedding_version,
    '1.0.0',
    encode(digest('legacy-index-config-v1', 'sha256'), 'hex'),
    expected_segment_count,
    CASE WHEN active_rank=1 THEN 'active' ELSE 'retired' END
FROM ranked;

INSERT INTO retrieval_index_generation_segments (
    tenant_id, generation_id, transcript_id, revision, segment_id, embedding, source_text_sha256
)
SELECT
    g.tenant_id, g.generation_id, e.transcript_id, e.revision, e.segment_id, e.embedding, e.source_text_sha256
FROM retrieval_index_generations AS g
JOIN transcript_segment_embeddings AS e
  ON e.tenant_id=g.tenant_id AND e.transcript_id=g.transcript_id AND e.revision=g.revision
 AND e.embedding_model=g.embedding_model AND e.embedding_version=g.embedding_version;

INSERT INTO retrieval_index_active_generations (tenant_id, transcript_id, generation_id)
SELECT tenant_id, transcript_id, generation_id
FROM retrieval_index_generations
WHERE state='active';

ALTER TABLE retrieval_index_generations ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrieval_index_generations FORCE ROW LEVEL SECURITY;
CREATE POLICY retrieval_index_generations_tenant_isolation ON retrieval_index_generations
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE retrieval_index_generation_segments ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrieval_index_generation_segments FORCE ROW LEVEL SECURITY;
CREATE POLICY retrieval_index_generation_segments_tenant_isolation ON retrieval_index_generation_segments
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE retrieval_index_active_generations ENABLE ROW LEVEL SECURITY;
ALTER TABLE retrieval_index_active_generations FORCE ROW LEVEL SECURITY;
CREATE POLICY retrieval_index_active_generations_tenant_isolation ON retrieval_index_active_generations
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

CREATE OR REPLACE FUNCTION voxpipe_invalidate_retrieval_generations_for_segment()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    UPDATE retrieval_index_generations AS g
       SET state='invalidated', retired_at=coalesce(retired_at, now()), updated_at=now()
     WHERE g.tenant_id=OLD.tenant_id
       AND g.generation_id IN (
           SELECT s.generation_id
           FROM retrieval_index_generation_segments AS s
           WHERE s.tenant_id=OLD.tenant_id
             AND s.transcript_id=OLD.transcript_id
             AND s.revision=OLD.revision
             AND s.segment_id=OLD.segment_id
       );
    DELETE FROM retrieval_index_active_generations AS a
     WHERE a.tenant_id=OLD.tenant_id
       AND a.transcript_id=OLD.transcript_id
       AND a.generation_id IN (
           SELECT s.generation_id
           FROM retrieval_index_generation_segments AS s
           WHERE s.tenant_id=OLD.tenant_id
             AND s.transcript_id=OLD.transcript_id
             AND s.revision=OLD.revision
             AND s.segment_id=OLD.segment_id
       );
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$;

CREATE TRIGGER invalidate_retrieval_generation_before_segment_delete
BEFORE DELETE ON transcript_segments
FOR EACH ROW EXECUTE FUNCTION voxpipe_invalidate_retrieval_generations_for_segment();

CREATE TRIGGER invalidate_retrieval_generation_before_segment_update
BEFORE UPDATE OF start_ms, end_ms, speaker_id, text ON transcript_segments
FOR EACH ROW
WHEN (
    OLD.start_ms IS DISTINCT FROM NEW.start_ms OR
    OLD.end_ms IS DISTINCT FROM NEW.end_ms OR
    OLD.speaker_id IS DISTINCT FROM NEW.speaker_id OR
    OLD.text IS DISTINCT FROM NEW.text
)
EXECUTE FUNCTION voxpipe_invalidate_retrieval_generations_for_segment();

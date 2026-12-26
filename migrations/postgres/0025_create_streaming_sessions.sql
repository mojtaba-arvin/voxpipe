-- Durable tenant-scoped streaming cursors and immutable event replay.
-- Audio payload bytes are intentionally not stored in PostgreSQL.
CREATE TABLE streaming_sessions (
    tenant_id UUID NOT NULL,
    session_id UUID NOT NULL,
    protocol_version TEXT NOT NULL CHECK (protocol_version = '1.0.0'),
    state TEXT NOT NULL
        CHECK (state IN ('created', 'active', 'completed', 'cancelled', 'expired', 'failed')),
    created_at_ms BIGINT NOT NULL CHECK (created_at_ms >= 0),
    expires_at_ms BIGINT NOT NULL,
    limits JSONB NOT NULL CHECK (jsonb_typeof(limits) = 'object'),
    owner_instance_id UUID NOT NULL,
    next_chunk_sequence INTEGER NOT NULL DEFAULT 0 CHECK (next_chunk_sequence >= 0),
    last_chunk_end_ms BIGINT NOT NULL DEFAULT 0 CHECK (last_chunk_end_ms >= 0),
    last_event_sequence INTEGER NOT NULL DEFAULT 0 CHECK (last_event_sequence >= 0),
    transcript_revision INTEGER NOT NULL DEFAULT 0 CHECK (transcript_revision >= 0),
    chunk_count INTEGER NOT NULL DEFAULT 0 CHECK (chunk_count >= 0),
    event_count INTEGER NOT NULL DEFAULT 0 CHECK (event_count >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, session_id),
    CHECK (expires_at_ms > created_at_ms),
    CHECK (next_chunk_sequence = chunk_count),
    CHECK (last_event_sequence = event_count)
);

CREATE INDEX streaming_sessions_tenant_active
    ON streaming_sessions (tenant_id, expires_at_ms, created_at)
    WHERE state IN ('created', 'active');
CREATE INDEX streaming_sessions_tenant_retention
    ON streaming_sessions (tenant_id, updated_at, session_id);

CREATE TABLE streaming_chunks (
    tenant_id UUID NOT NULL,
    session_id UUID NOT NULL,
    chunk_sequence INTEGER NOT NULL CHECK (chunk_sequence >= 0),
    chunk_id UUID NOT NULL,
    start_ms BIGINT NOT NULL CHECK (start_ms >= 0),
    duration_ms INTEGER NOT NULL CHECK (duration_ms BETWEEN 1 AND 1000),
    byte_length INTEGER NOT NULL CHECK (byte_length BETWEEN 1 AND 1048576),
    payload_sha256 TEXT NOT NULL CHECK (payload_sha256 ~ '^[a-f0-9]{64} TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, session_id, chunk_sequence),
    UNIQUE (tenant_id, session_id, chunk_id),
    FOREIGN KEY (tenant_id, session_id)
        REFERENCES streaming_sessions (tenant_id, session_id) ON DELETE CASCADE
);

CREATE TABLE streaming_events (
    tenant_id UUID NOT NULL,
    session_id UUID NOT NULL,
    event_sequence INTEGER NOT NULL CHECK (event_sequence >= 1),
    event_id TEXT NOT NULL CHECK (length(event_id) BETWEEN 1 AND 80),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'transcript.partial', 'transcript.final',
        'session.cancelled', 'session.completed', 'session.expired', 'session.failed'
    )),
    protocol_version TEXT NOT NULL CHECK (protocol_version = '1.0.0'),
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, session_id, event_sequence),
    UNIQUE (tenant_id, session_id, event_id),
    FOREIGN KEY (tenant_id, session_id)
        REFERENCES streaming_sessions (tenant_id, session_id) ON DELETE CASCADE
);

CREATE INDEX streaming_events_tenant_replay
    ON streaming_events (tenant_id, session_id, event_sequence);

ALTER TABLE streaming_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE streaming_sessions FORCE ROW LEVEL SECURITY;
CREATE POLICY streaming_sessions_tenant_isolation ON streaming_sessions
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE streaming_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE streaming_chunks FORCE ROW LEVEL SECURITY;
CREATE POLICY streaming_chunks_tenant_isolation ON streaming_chunks
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE streaming_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE streaming_events FORCE ROW LEVEL SECURITY;
CREATE POLICY streaming_events_tenant_isolation ON streaming_events
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_sessions TO voxpipe_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_chunks TO voxpipe_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_events TO voxpipe_app;
    END IF;
END;
$$;
),
    content_type TEXT NOT NULL CHECK (content_type IN ('audio/pcm', 'audio/wav')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, session_id, chunk_sequence),
    UNIQUE (tenant_id, session_id, chunk_id),
    FOREIGN KEY (tenant_id, session_id)
        REFERENCES streaming_sessions (tenant_id, session_id) ON DELETE CASCADE
);

CREATE TABLE streaming_events (
    tenant_id UUID NOT NULL,
    session_id UUID NOT NULL,
    event_sequence INTEGER NOT NULL CHECK (event_sequence >= 1),
    event_id TEXT NOT NULL CHECK (length(event_id) BETWEEN 1 AND 80),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'transcript.partial', 'transcript.final',
        'session.cancelled', 'session.completed', 'session.expired', 'session.failed'
    )),
    payload JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, session_id, event_sequence),
    UNIQUE (tenant_id, session_id, event_id),
    FOREIGN KEY (tenant_id, session_id)
        REFERENCES streaming_sessions (tenant_id, session_id) ON DELETE CASCADE
);

CREATE INDEX streaming_events_tenant_replay
    ON streaming_events (tenant_id, session_id, event_sequence);

ALTER TABLE streaming_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE streaming_sessions FORCE ROW LEVEL SECURITY;
CREATE POLICY streaming_sessions_tenant_isolation ON streaming_sessions
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE streaming_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE streaming_chunks FORCE ROW LEVEL SECURITY;
CREATE POLICY streaming_chunks_tenant_isolation ON streaming_chunks
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

ALTER TABLE streaming_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE streaming_events FORCE ROW LEVEL SECURITY;
CREATE POLICY streaming_events_tenant_isolation ON streaming_events
    USING (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('voxpipe.tenant_id', true), '')::uuid);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'voxpipe_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_sessions TO voxpipe_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_chunks TO voxpipe_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON streaming_events TO voxpipe_app;
    END IF;
END;
$$;

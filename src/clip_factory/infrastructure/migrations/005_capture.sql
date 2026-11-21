ALTER TABLE capture_sessions ADD COLUMN raw_cleanup_at timestamptz;
CREATE INDEX capture_sessions_retired_cleanup ON capture_sessions(node_id,ended_at)
    WHERE state='ended' AND raw_cleanup_at IS NULL;

CREATE TABLE capture_segments (
    session_id text NOT NULL REFERENCES capture_sessions(id),
    epoch integer NOT NULL CHECK (epoch >= 0),
    sequence integer NOT NULL CHECK (sequence >= 0),
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    end_ms bigint NOT NULL CHECK (end_ms > start_ms),
    relative_path text NOT NULL,
    anchor_utc timestamptz NOT NULL,
    size_bytes bigint NOT NULL CHECK (size_bytes > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz,
    PRIMARY KEY(session_id,epoch,sequence),
    UNIQUE(relative_path)
);
CREATE INDEX capture_segments_timeline ON capture_segments(session_id,start_ms);
CREATE TABLE capture_windows (
    session_id text NOT NULL REFERENCES capture_sessions(id),
    candidate_key text NOT NULL,
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    end_ms bigint NOT NULL CHECK (end_ms > start_ms),
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','materialized','missed','expired','discarded')),
    reason text,
    source_id text,
    run_id text,
    evidence jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(session_id,candidate_key)
);
CREATE INDEX capture_windows_pending ON capture_windows(session_id,state);

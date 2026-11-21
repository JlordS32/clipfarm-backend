CREATE TABLE live_signal_state (
    session_id text PRIMARY KEY REFERENCES capture_sessions(id),
    state jsonb NOT NULL DEFAULT '{}',
    updated_at timestamptz NOT NULL DEFAULT now()
);

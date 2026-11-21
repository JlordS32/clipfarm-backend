CREATE TABLE process_heartbeats (
    instance_id text PRIMARY KEY,
    role text NOT NULL CHECK (role IN ('scanner', 'worker')),
    host text NOT NULL,
    pid integer NOT NULL CHECK (pid > 0),
    started_at timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX process_heartbeats_seen_idx ON process_heartbeats(role, last_seen_at);

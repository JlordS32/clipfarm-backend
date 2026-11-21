CREATE TABLE watched_channels (
    id text PRIMARY KEY,
    provider text NOT NULL,
    channel_id text NOT NULL,
    config jsonb NOT NULL,
    enabled boolean NOT NULL DEFAULT true,
    candidate_enabled boolean NOT NULL DEFAULT true,
    observed_state text NOT NULL DEFAULT 'unknown' CHECK(observed_state IN ('live','offline','unknown')),
    observation jsonb NOT NULL DEFAULT '{}',
    observed_at timestamptz,
    last_success_at timestamptz,
    next_check_at timestamptz NOT NULL DEFAULT now(),
    failures integer NOT NULL DEFAULT 0,
    transition_since timestamptz,
    offline_count integer NOT NULL DEFAULT 0,
    capture_intent boolean NOT NULL DEFAULT false,
    intent_reason text NOT NULL DEFAULT 'not_observed',
    broadcast_id text,
    original_url text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(provider,channel_id)
);
CREATE INDEX watched_channels_due_idx ON watched_channels(next_check_at,id) WHERE enabled;
CREATE TABLE observer_leadership (
    id integer PRIMARY KEY CHECK(id=1),
    owner_id text,
    token text,
    lease_until timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO observer_leadership(id) VALUES(1);
CREATE TABLE capture_sessions (
    id text PRIMARY KEY,
    watch_id text NOT NULL REFERENCES watched_channels(id),
    provider text NOT NULL,
    broadcast_id text NOT NULL,
    original_url text NOT NULL,
    creator text NOT NULL,
    model text NOT NULL,
    state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','recording','draining','ended')),
    reason text NOT NULL DEFAULT 'awaiting_recorder',
    node_id text,
    lease_token text,
    lease_until timestamptz,
    epoch integer NOT NULL DEFAULT -1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    ended_at timestamptz,
    UNIQUE(watch_id,broadcast_id),
    UNIQUE(provider,broadcast_id)
);
CREATE INDEX capture_sessions_claim_idx ON capture_sessions(state,lease_until,created_at);

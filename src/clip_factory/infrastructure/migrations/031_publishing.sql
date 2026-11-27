-- Publishing approved clips to connected YouTube channels.

-- Per-channel refresh tokens and per-upload session URLs are stored as numbered secrets.
ALTER TABLE stored_secrets DROP CONSTRAINT stored_secrets_name_check;
ALTER TABLE stored_secrets
    ADD CONSTRAINT stored_secrets_name_check CHECK (name ~ '^[a-z]+\.[a-z0-9_]+$');

ALTER TABLE process_heartbeats DROP CONSTRAINT process_heartbeats_role_check;
ALTER TABLE process_heartbeats
    ADD CONSTRAINT process_heartbeats_role_check CHECK (role IN ('scanner', 'worker', 'publisher'));

-- One sign-in started from Night Studio. Only a digest of its single-use state is kept.
CREATE TABLE publishing_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider text NOT NULL CHECK (provider IN ('youtube')),
    state_digest text NOT NULL UNIQUE CHECK (state_digest ~ '^[0-9a-f]{64}$'),
    client_mode text NOT NULL CHECK (client_mode IN ('clipfarm', 'own')),
    redirect_uri text NOT NULL CHECK (char_length(redirect_uri) <= 200),
    expires_at timestamptz NOT NULL,
    used_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE publishing_channels (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    provider text NOT NULL CHECK (provider IN ('youtube')),
    channel_id text NOT NULL CHECK (char_length(channel_id) BETWEEN 1 AND 100),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
    avatar_url text CHECK (char_length(avatar_url) <= 1000),
    client_mode text NOT NULL CHECK (client_mode IN ('clipfarm', 'own')),
    -- The Google Cloud project whose daily upload quota this channel spends.
    client_key text NOT NULL CHECK (char_length(client_key) BETWEEN 1 AND 100),
    state text NOT NULL DEFAULT 'connected'
        CHECK (state IN ('connected', 'reconnect_required', 'disconnected')),
    paused_until timestamptz,
    pause_reason text,
    defaults jsonb NOT NULL DEFAULT '{}',
    connected_at timestamptz NOT NULL DEFAULT now(),
    checked_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (provider, channel_id)
);

-- Which channel a streamer's clips are proposed for.
CREATE TABLE publishing_routes (
    profile_id text PRIMARY KEY REFERENCES streamer_profiles(id) ON DELETE CASCADE,
    channel_id bigint NOT NULL REFERENCES publishing_channels(id) ON DELETE CASCADE
);

-- One approved revision sent to one channel, bound to the revision's artifact digest.
CREATE TABLE publications (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id),
    revision_id bigint NOT NULL REFERENCES clip_revisions(id),
    artifact_id text NOT NULL REFERENCES artifacts(id),
    channel_id bigint NOT NULL REFERENCES publishing_channels(id),
    idempotency_key text NOT NULL UNIQUE CHECK (char_length(idempotency_key) <= 300),
    metadata jsonb NOT NULL,
    state text NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued', 'uploading', 'processing', 'published', 'failed', 'cancelled', 'unconfirmed')),
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token text,
    lease_until timestamptz,
    worker_id text,
    size_bytes bigint CHECK (size_bytes >= 0),
    bytes_sent bigint NOT NULL DEFAULT 0 CHECK (bytes_sent >= 0),
    -- Once the last byte has been sent, a lost session can no longer prove that no video was made.
    final_chunk_sent boolean NOT NULL DEFAULT false,
    video_id text CHECK (char_length(video_id) <= 100),
    applied_privacy text,
    private_locked boolean NOT NULL DEFAULT false,
    error_code text,
    error_message text CHECK (char_length(error_message) <= 500),
    upload_started_at timestamptz,
    processing_since timestamptz,
    published_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX publications_once_per_channel_idx
    ON publications(revision_id, channel_id) WHERE state <> 'cancelled';
CREATE INDEX publications_available_idx
    ON publications(available_at, id) WHERE state IN ('queued', 'uploading', 'processing');
CREATE INDEX publications_run_idx ON publications(run_id, id);
CREATE INDEX publications_started_idx ON publications(upload_started_at) WHERE upload_started_at IS NOT NULL;

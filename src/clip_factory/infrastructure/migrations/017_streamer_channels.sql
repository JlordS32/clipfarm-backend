ALTER TABLE streamer_profiles
    DROP CONSTRAINT streamer_profiles_name_key_check,
    ADD CHECK (char_length(name_key) BETWEEN 1 AND 600),
    ADD COLUMN avatar_override text CHECK (char_length(avatar_override) <= 32768);

CREATE TABLE streamer_channels (
    id text PRIMARY KEY,
    profile_id text REFERENCES streamer_profiles(id),
    provider text NOT NULL CHECK (provider IN ('youtube', 'twitch')),
    channel_id text NOT NULL CHECK (char_length(channel_id) BETWEEN 1 AND 200),
    handle text CHECK (handle IS NULL OR (provider = 'youtube' AND char_length(handle) BETWEEN 1 AND 200)),
    name text CHECK (char_length(name) BETWEEN 1 AND 200),
    avatar_url text CHECK (char_length(avatar_url) <= 2000),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (provider, channel_id)
);
CREATE UNIQUE INDEX streamer_channels_handle_idx ON streamer_channels(provider, handle)
    WHERE handle IS NOT NULL;
CREATE INDEX streamer_channels_profile_idx ON streamer_channels(profile_id, created_at, id)
    WHERE profile_id IS NOT NULL;

INSERT INTO streamer_channels(id, profile_id, provider, channel_id)
SELECT gen_random_uuid()::text, id, provider, channel_id
FROM streamer_profiles WHERE provider IS NOT NULL
ORDER BY created_at, id;

INSERT INTO streamer_channels(id, profile_id, provider, channel_id)
SELECT gen_random_uuid()::text, profile_id, provider, channel_id
FROM watched_channels WHERE profile_id IS NOT NULL
ON CONFLICT (provider, channel_id) DO NOTHING;

ALTER TABLE streamer_profiles DROP COLUMN provider, DROP COLUMN channel_id;
ALTER TABLE recording_scans ADD COLUMN profile_assigned boolean NOT NULL DEFAULT false;

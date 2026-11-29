-- Automated streamer profiles and the rules that decide when their live streams are recorded and clipped.
CREATE TABLE streamer_automation (
    profile_id text PRIMARY KEY REFERENCES streamer_profiles(id) ON DELETE CASCADE,
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE automation_rules (
    id text PRIMARY KEY,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    -- NULL applies the rule to every automated profile.
    profile_id text REFERENCES streamer_profiles(id) ON DELETE CASCADE,
    position integer NOT NULL CHECK (position > 0),
    enabled boolean NOT NULL DEFAULT true,
    conditions jsonb NOT NULL CHECK (jsonb_typeof(conditions) = 'object'),
    actions jsonb NOT NULL CHECK (jsonb_typeof(actions) = 'object'),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX automation_rules_profile_idx ON automation_rules(profile_id, position);

-- The rule and version in force for a watch's live stream, copied to the recording it starts.
ALTER TABLE watched_channels ADD COLUMN automation jsonb
    CHECK (automation IS NULL OR jsonb_typeof(automation) = 'object');
ALTER TABLE capture_sessions ADD COLUMN automation jsonb
    CHECK (automation IS NULL OR jsonb_typeof(automation) = 'object');

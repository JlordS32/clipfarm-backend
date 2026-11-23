CREATE TABLE streamer_profiles (
    id text PRIMARY KEY,
    name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 200),
    name_key text NOT NULL CHECK (char_length(name_key) BETWEEN 1 AND 600),
    notes text CHECK (notes IS NULL OR char_length(notes) <= 2000),
    provider text CHECK (provider IS NULL OR provider IN ('youtube', 'twitch')),
    channel_id text CHECK (channel_id IS NULL OR char_length(channel_id) BETWEEN 1 AND 200),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((provider IS NULL) = (channel_id IS NULL))
);
CREATE UNIQUE INDEX streamer_profiles_channel_idx
    ON streamer_profiles(provider, channel_id) WHERE provider IS NOT NULL;
CREATE INDEX streamer_profiles_name_key_idx ON streamer_profiles(name_key);

ALTER TABLE watched_channels
    ADD COLUMN profile_id text REFERENCES streamer_profiles(id);
ALTER TABLE recording_scans
    ADD COLUMN profile_id text REFERENCES streamer_profiles(id);
ALTER TABLE runs
    ADD COLUMN profile_id text REFERENCES streamer_profiles(id);

CREATE INDEX recording_scans_profile_idx
    ON recording_scans(profile_id) WHERE profile_id IS NOT NULL AND deleted_at IS NULL;
CREATE INDEX runs_profile_idx
    ON runs(profile_id) WHERE profile_id IS NOT NULL AND deleted_at IS NULL;

INSERT INTO streamer_profiles(id, name, name_key, provider, channel_id)
SELECT gen_random_uuid()::text,
       left(btrim(config->>'creator'), 200),
       lower(btrim(regexp_replace(left(btrim(config->>'creator'), 200), '\s+', ' ', 'g'))),
       provider,
       channel_id
FROM watched_channels
WHERE config->>'creator' IS NOT NULL AND btrim(config->>'creator') <> '';

UPDATE watched_channels w
SET profile_id = p.id
FROM streamer_profiles p
WHERE p.provider = w.provider AND p.channel_id = w.channel_id;

INSERT INTO streamer_profiles(id, name, name_key)
SELECT gen_random_uuid()::text, s.creator, s.name_key
FROM (
    SELECT DISTINCT ON (lower(btrim(regexp_replace(left(btrim(creator), 200), '\s+', ' ', 'g'))))
        left(btrim(creator), 200) AS creator,
        lower(btrim(regexp_replace(left(btrim(creator), 200), '\s+', ' ', 'g'))) AS name_key
    FROM recording_scans
    WHERE deleted_at IS NULL AND creator IS NOT NULL AND creator ~ '[^[:space:]]'
    ORDER BY lower(btrim(regexp_replace(left(btrim(creator), 200), '\s+', ' ', 'g'))), created_at, id
) s
WHERE NOT EXISTS (
    SELECT 1 FROM streamer_profiles p WHERE p.name_key = s.name_key
);

UPDATE recording_scans s
SET profile_id = p.id
FROM (
    SELECT DISTINCT ON (name_key) id, name_key
    FROM streamer_profiles
    ORDER BY name_key, (provider IS NOT NULL) DESC, created_at, id
) p
WHERE s.profile_id IS NULL
  AND s.creator IS NOT NULL
  AND p.name_key = lower(btrim(regexp_replace(left(btrim(s.creator), 200), '\s+', ' ', 'g')));

UPDATE runs r
SET profile_id = s.profile_id,
    source_metadata = r.source_metadata || jsonb_build_object('profile_id', s.profile_id)
FROM scan_candidates c
JOIN recording_scans s ON s.id = c.scan_id
WHERE c.run_id = r.id AND s.profile_id IS NOT NULL AND r.profile_id IS NULL;

INSERT INTO streamer_profiles(id, name, name_key)
SELECT gen_random_uuid()::text, s.creator, s.name_key
FROM (
    SELECT DISTINCT ON (lower(btrim(regexp_replace(left(btrim(source_metadata->'credit'->>'creator'), 200), '\s+', ' ', 'g'))))
        left(btrim(source_metadata->'credit'->>'creator'), 200) AS creator,
        lower(btrim(regexp_replace(left(btrim(source_metadata->'credit'->>'creator'), 200), '\s+', ' ', 'g'))) AS name_key
    FROM runs
    WHERE deleted_at IS NULL
      AND source_metadata->'credit'->>'creator' IS NOT NULL
      AND source_metadata->'credit'->>'creator' ~ '[^[:space:]]'
    ORDER BY lower(btrim(regexp_replace(left(btrim(source_metadata->'credit'->>'creator'), 200), '\s+', ' ', 'g'))), created_at, id
) s
WHERE NOT EXISTS (
    SELECT 1 FROM streamer_profiles p WHERE p.name_key = s.name_key
);

UPDATE runs r
SET profile_id = p.id,
    source_metadata = r.source_metadata || jsonb_build_object('profile_id', p.id)
FROM (
    SELECT DISTINCT ON (name_key) id, name_key
    FROM streamer_profiles
    ORDER BY name_key, (provider IS NOT NULL) DESC, created_at, id
) p
WHERE r.profile_id IS NULL
  AND r.source_metadata->'credit'->>'creator' IS NOT NULL
  AND p.name_key = lower(btrim(regexp_replace(left(btrim(r.source_metadata->'credit'->>'creator'), 200), '\s+', ' ', 'g')));

CREATE CONSTRAINT TRIGGER dashboard_scan_profile_changed
    AFTER UPDATE ON recording_scans DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (OLD.profile_id IS DISTINCT FROM NEW.profile_id)
    EXECUTE FUNCTION publish_dashboard_change();

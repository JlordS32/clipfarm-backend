-- Owner-designed clip layouts. A run copies the layout it renders with, so editing or deleting one never
-- changes clips already made.
CREATE TABLE clip_layouts (
    id text PRIMARY KEY,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    spec jsonb NOT NULL CHECK (jsonb_typeof(spec) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    deleted_at timestamptz
);
CREATE INDEX clip_layouts_live_idx ON clip_layouts(lower(name), id) WHERE deleted_at IS NULL;

-- A recording may choose a saved layout as `custom:<layout id>` besides the built-in layouts.
ALTER TABLE recording_scans DROP CONSTRAINT recording_scans_clip_layout_check;
ALTER TABLE recording_scans ADD CONSTRAINT recording_scans_clip_layout_check CHECK (
    clip_layout IN ('auto', 'blur', 'fill', 'react', 'stack')
    OR clip_layout ~ '^custom:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
);

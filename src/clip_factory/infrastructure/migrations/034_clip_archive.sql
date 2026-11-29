-- A clip the owner deleted waits here, hidden but with its files, until they restore or purge it.
ALTER TABLE runs ADD COLUMN clip_archived_at timestamptz;
CREATE INDEX runs_clip_archive_idx ON runs(clip_archived_at) WHERE clip_archived_at IS NOT NULL;

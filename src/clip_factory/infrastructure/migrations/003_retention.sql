ALTER TABLE artifacts ADD COLUMN deleted_at timestamptz;
CREATE INDEX artifacts_retention_idx ON artifacts(created_at) WHERE deleted_at IS NULL;

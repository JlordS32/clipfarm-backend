ALTER TABLE recording_scans ADD COLUMN deleted_at timestamptz;
ALTER TABLE runs ADD COLUMN deleted_at timestamptz;
ALTER TABLE runs ADD COLUMN clip_deleted_at timestamptz;
CREATE INDEX scan_candidates_run_idx ON scan_candidates(run_id) WHERE run_id IS NOT NULL;

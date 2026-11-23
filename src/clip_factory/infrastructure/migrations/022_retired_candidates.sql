-- A rescan retires picked moments that produced nothing usable (skipped, failed, cancelled or deleted), so
-- their part of the recording can be found again. Retired rows stay to keep the link to their runs.
ALTER TABLE scan_candidates DROP CONSTRAINT scan_candidates_state_check;
ALTER TABLE scan_candidates ADD CONSTRAINT scan_candidates_state_check
    CHECK (state IN ('available', 'requested', 'queued', 'retired'));

ALTER TABLE recording_scans ADD COLUMN initial_model text;
ALTER TABLE scan_candidates ADD COLUMN picked_model text;

UPDATE scan_candidates c
SET picked_model = s.model
FROM recording_scans s
WHERE c.scan_id = s.id AND c.state = 'requested';

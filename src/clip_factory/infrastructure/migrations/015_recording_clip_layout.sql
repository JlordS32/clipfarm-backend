ALTER TABLE recording_scans
    ADD COLUMN clip_layout text CHECK (clip_layout IN ('auto', 'blur', 'fill', 'react', 'stack'));

CREATE CONSTRAINT TRIGGER dashboard_scan_layout_changed
    AFTER UPDATE ON recording_scans DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (OLD.clip_layout IS DISTINCT FROM NEW.clip_layout)
    EXECUTE FUNCTION publish_dashboard_change();

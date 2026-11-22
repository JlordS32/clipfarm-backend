CREATE TABLE dashboard_changes (
    cursor bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payload jsonb NOT NULL
);

CREATE FUNCTION publish_dashboard_change() RETURNS trigger
LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
DECLARE
    change jsonb;
BEGIN
    CASE TG_TABLE_NAME
        WHEN 'events' THEN
            change := jsonb_strip_nulls(jsonb_build_object(
                'kind', NEW.kind,
                'event_id', NEW.id,
                'run_id', NEW.run_id,
                'scan_id', NEW.data->>'scan_id'
            ));
        WHEN 'recording_scans' THEN
            change := jsonb_build_object('kind', 'scan_updated', 'scan_id', NEW.id);
        WHEN 'scan_candidates' THEN
            change := jsonb_strip_nulls(jsonb_build_object(
                'kind', 'scan_candidate_updated', 'scan_id', NEW.scan_id,
                'candidate_id', NEW.id, 'run_id', NEW.run_id
            ));
    END CASE;

    -- Allocate cursors at commit, under one lock, so a later commit cannot
    -- introduce an event behind a cursor a client has already acknowledged.
    PERFORM pg_advisory_xact_lock(73120305);
    INSERT INTO dashboard_changes(payload) VALUES(change);
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER dashboard_activity_added
    AFTER INSERT ON events DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION publish_dashboard_change();

CREATE CONSTRAINT TRIGGER dashboard_scan_changed
    AFTER UPDATE ON recording_scans DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (
        OLD.state IS DISTINCT FROM NEW.state
        OR OLD.reason IS DISTINCT FROM NEW.reason
        OR OLD.name IS DISTINCT FROM NEW.name
        OR OLD.duration_ms IS DISTINCT FROM NEW.duration_ms
        OR OLD.scanned_through_ms IS DISTINCT FROM NEW.scanned_through_ms
    ) EXECUTE FUNCTION publish_dashboard_change();

CREATE CONSTRAINT TRIGGER dashboard_candidate_changed
    AFTER UPDATE ON scan_candidates DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (
        OLD.state IS DISTINCT FROM NEW.state
        OR OLD.reason IS DISTINCT FROM NEW.reason
        OR OLD.run_id IS DISTINCT FROM NEW.run_id
    ) EXECUTE FUNCTION publish_dashboard_change();

-- The live loop and the recorder run under `clipfarm start` and report heartbeats like the other processes.
ALTER TABLE process_heartbeats DROP CONSTRAINT process_heartbeats_role_check;
ALTER TABLE process_heartbeats
    ADD CONSTRAINT process_heartbeats_role_check
    CHECK (role IN ('scanner', 'worker', 'publisher', 'live', 'recorder'));

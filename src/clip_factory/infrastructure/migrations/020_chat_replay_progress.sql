-- How far into the recording the chat replay download has reached while a scan ranks its moments.
ALTER TABLE recording_scans
    ADD COLUMN chat_replay_through_ms bigint CHECK (chat_replay_through_ms IS NULL OR chat_replay_through_ms >= 0);

CREATE UNIQUE INDEX runs_submission_idx ON runs(
    source_id, (md5(snapshot::text)), stream_key
);
CREATE TABLE submission_commands (
    idempotency_key text PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id)
);
CREATE INDEX submission_commands_run_idx ON submission_commands(run_id);
INSERT INTO submission_commands(idempotency_key,run_id) SELECT idempotency_key,id FROM runs;

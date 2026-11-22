CREATE TABLE clip_edit_requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id),
    base_revision_id bigint NOT NULL REFERENCES clip_revisions(id),
    job_id bigint NOT NULL UNIQUE REFERENCES jobs(id),
    idempotency_key text NOT NULL,
    changes jsonb NOT NULL,
    edit_decision jsonb NOT NULL,
    captions jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(run_id, idempotency_key)
);

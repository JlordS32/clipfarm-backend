CREATE TABLE streams (
    stream_key text PRIMARY KEY,
    last_claim timestamptz NOT NULL DEFAULT '-infinity'
);
CREATE TABLE runs (
    id text PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    source_id text NOT NULL,
    source_metadata jsonb NOT NULL,
    snapshot jsonb NOT NULL,
    context jsonb NOT NULL DEFAULT '{}',
    stream_key text NOT NULL REFERENCES streams(stream_key),
    state text NOT NULL DEFAULT 'queued',
    disposition text,
    rerenders integer NOT NULL DEFAULT 0,
    revision integer NOT NULL DEFAULT 0,
    current_revision_id bigint,
    approved_revision_id bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX runs_created_idx ON runs(created_at, id);
CREATE INDEX runs_source_idx ON runs(source_id);
CREATE TABLE jobs (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id),
    stage text NOT NULL CHECK (stage IN ('prepare','select','render','assess')),
    revision integer NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    attempts integer NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_token text,
    lease_until timestamptz,
    worker_id text,
    error jsonb,
    result jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(run_id, stage, revision)
);
CREATE INDEX jobs_available_idx ON jobs(available_at,id) WHERE status='queued';
CREATE INDEX jobs_lease_idx ON jobs(lease_until) WHERE status='running';
CREATE INDEX jobs_run_idx ON jobs(run_id);
CREATE TABLE artifacts (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    kind text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE artifact_references (
    run_id text NOT NULL REFERENCES runs(id),
    artifact_id text NOT NULL REFERENCES artifacts(id),
    purpose text NOT NULL,
    PRIMARY KEY(run_id,artifact_id,purpose)
);
CREATE INDEX artifact_reference_artifact_idx ON artifact_references(artifact_id);
CREATE TABLE clip_revisions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id),
    revision integer NOT NULL,
    artifact_id text NOT NULL REFERENCES artifacts(id),
    decision jsonb NOT NULL,
    technical jsonb NOT NULL,
    assessment jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(run_id,revision)
);
ALTER TABLE runs ADD FOREIGN KEY(current_revision_id) REFERENCES clip_revisions(id);
ALTER TABLE runs ADD FOREIGN KEY(approved_revision_id) REFERENCES clip_revisions(id);
CREATE TABLE reviews (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id text NOT NULL REFERENCES runs(id),
    revision_id bigint NOT NULL REFERENCES clip_revisions(id),
    action text NOT NULL CHECK(action IN ('approve','reject','changes_requested')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX reviews_run_idx ON reviews(run_id,id);
CREATE TABLE account_state (
    id integer PRIMARY KEY CHECK(id=1),
    state text NOT NULL DEFAULT 'ready',
    reason text,
    reset_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO account_state(id) VALUES(1);
CREATE TABLE invocations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id text NOT NULL,
    job_id bigint NOT NULL REFERENCES jobs(id),
    lease_token text NOT NULL,
    workspace text NOT NULL,
    state text NOT NULL DEFAULT 'reserved',
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX invocations_source_idx ON invocations(source_id);
CREATE UNIQUE INDEX invocation_account_slot ON invocations((1))
    WHERE state IN ('reserved','ambiguous');
CREATE TABLE events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id text REFERENCES runs(id),
    kind text NOT NULL,
    data jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);

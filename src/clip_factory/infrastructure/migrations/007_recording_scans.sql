CREATE TABLE recording_scans (
    id text PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    url text NOT NULL,
    model text NOT NULL,
    state text NOT NULL DEFAULT 'queued'
        CHECK (state IN ('queued','scanning','ready','no_candidates','partial','failed','cancelled')),
    reason text,
    creator text,
    duration_ms bigint CHECK (duration_ms > 0),
    scan_end_ms bigint CHECK (scan_end_ms > 0),
    scanned_through_ms bigint NOT NULL DEFAULT 0 CHECK (scanned_through_ms >= 0),
    coverage jsonb NOT NULL DEFAULT '[]',
    gaps jsonb NOT NULL DEFAULT '[]',
    detector jsonb NOT NULL,
    detector_state jsonb NOT NULL DEFAULT '{}',
    open_candidate_id bigint,
    candidate_floor_ms bigint NOT NULL DEFAULT 0 CHECK (candidate_floor_ms >= 0),
    consecutive_failures integer NOT NULL DEFAULT 0,
    scan_elapsed_ms bigint NOT NULL DEFAULT 0,
    max_candidates integer NOT NULL CHECK (max_candidates > 0),
    suppressed_candidates integer NOT NULL DEFAULT 0,
    worker_id text,
    lease_token text,
    lease_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX recording_scans_claim_idx ON recording_scans(state, lease_until, created_at);
CREATE INDEX recording_scans_created_idx ON recording_scans(created_at, id);

CREATE TABLE scan_candidates (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scan_id text NOT NULL REFERENCES recording_scans(id),
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    end_ms bigint NOT NULL CHECK (end_ms > start_ms),
    anchor_ms bigint NOT NULL CHECK (anchor_ms >= start_ms AND anchor_ms <= end_ms),
    strength double precision NOT NULL,
    evidence jsonb NOT NULL,
    preview_url text NOT NULL,
    state text NOT NULL DEFAULT 'available' CHECK (state IN ('available','requested','queued')),
    reason text,
    run_id text,
    picked_at timestamptz,
    queued_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX scan_candidates_scan_idx ON scan_candidates(scan_id, id);
CREATE INDEX scan_candidates_requested_idx ON scan_candidates(picked_at, id) WHERE state = 'requested';

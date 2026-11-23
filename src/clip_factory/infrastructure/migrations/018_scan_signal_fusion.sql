-- Per-second audio levels of each scanned chunk, kept so the finished scan can fuse audio with other signals.
CREATE TABLE scan_audio_levels (
    scan_id text NOT NULL REFERENCES recording_scans(id),
    start_ms bigint NOT NULL CHECK (start_ms >= 0),
    levels real[] NOT NULL CHECK (cardinality(levels) BETWEEN 1 AND 3600),
    PRIMARY KEY (scan_id, start_ms)
);

-- Which signals the fusion stage could use, and each candidate's fused score and per-signal breakdown.
ALTER TABLE recording_scans
    ADD COLUMN signals jsonb CHECK (signals IS NULL OR jsonb_typeof(signals) = 'array');
ALTER TABLE scan_candidates
    ADD COLUMN score double precision,
    ADD COLUMN signals jsonb CHECK (signals IS NULL OR jsonb_typeof(signals) = 'array');

WITH scans AS (
    SELECT s.*, (s.created_at AT TIME ZONE %(timezone)s)::date AS day,
           s.created_at >= %(start)s AS is_current,
           (s.state IN ('ready', 'no_candidates')
            OR (s.state = 'partial' AND s.coverage <> '[]'::jsonb)) AS has_results,
           COALESCE(coverage.total, 0) AS covered_ms
    FROM recording_scans s
    LEFT JOIN LATERAL (
        SELECT sum((part->>1)::bigint - (part->>0)::bigint) AS total
        FROM jsonb_array_elements(s.coverage) part
    ) coverage ON true
    WHERE s.created_at >= %(previous)s AND s.created_at < %(end)s
      AND (%(provider)s::text IS NULL OR
           CASE WHEN split_part(s.url, '/', 3) IN ('youtu.be', 'www.youtube.com', 'youtube.com')
                THEN 'youtube'
                WHEN split_part(s.url, '/', 3) IN ('www.twitch.tv', 'twitch.tv')
                THEN 'twitch' END = %(provider)s)
      AND (%(profile_id)s::text IS NULL OR s.profile_id = %(profile_id)s)
), scopes AS (
    SELECT 'current' AS kind, '' AS key
    UNION ALL SELECT 'previous', ''
    UNION ALL SELECT 'day', to_char(%(start_date)s::date + offset_day, 'YYYY-MM-DD')
        FROM generate_series(0, %(day_count)s - 1) offset_day
    UNION ALL SELECT DISTINCT 'streamer', COALESCE(profile_id, '') FROM scans WHERE is_current
), membership AS (
    SELECT id, CASE WHEN is_current THEN 'current' ELSE 'previous' END AS kind, '' AS key FROM scans
    UNION ALL SELECT id, 'day', to_char(day, 'YYYY-MM-DD') FROM scans WHERE is_current
    UNION ALL SELECT id, 'streamer', COALESCE(profile_id, '') FROM scans WHERE is_current
), scan_counts AS (
    SELECT m.kind, m.key, count(*) AS scans, count(*) FILTER (WHERE s.has_results) AS recordings,
           sum(s.covered_ms) AS covered_ms, sum(s.scan_end_ms) AS planned_ms
    FROM membership m JOIN scans s ON s.id = m.id GROUP BY m.kind, m.key
), candidates AS (
    SELECT m.kind, m.key, c.*
    FROM membership m JOIN scans s ON s.id = m.id
    JOIN scan_candidates c ON c.scan_id = s.id
    -- A rescan retires picks that made nothing and offers their window again, so they no longer count.
    WHERE s.has_results AND c.state <> 'retired'
), candidate_counts AS (
    SELECT kind, key, count(*) AS candidates, count(picked_at) AS picked,
           count(*) FILTER (WHERE run_id IS NOT NULL) AS queued,
           count(*) FILTER (WHERE state = 'requested') AS waiting
    FROM candidates GROUP BY kind, key
), scoped_runs AS (
    SELECT DISTINCT kind, key, run_id FROM candidates WHERE run_id IS NOT NULL
), run_counts AS (
    SELECT m.kind, m.key, count(*) AS rendered, count(verdict.action) AS reviewed,
           count(*) FILTER (WHERE verdict.action = 'approve') AS approved
    FROM scoped_runs m
    JOIN LATERAL (
        SELECT id FROM clip_revisions WHERE run_id = m.run_id ORDER BY revision DESC LIMIT 1
    ) latest ON true
    LEFT JOIN LATERAL (
        SELECT action FROM reviews WHERE revision_id = latest.id ORDER BY id DESC LIMIT 1
    ) verdict ON true
    GROUP BY m.kind, m.key
), figures AS (
    SELECT s.kind, s.key, jsonb_build_object(
        'scans', COALESCE(sc.scans, 0), 'recordings', COALESCE(sc.recordings, 0),
        'covered_ms', COALESCE(sc.covered_ms, 0), 'planned_ms', COALESCE(sc.planned_ms, 0),
        'candidates', COALESCE(c.candidates, 0), 'picked', COALESCE(c.picked, 0),
        'queued', COALESCE(c.queued, 0), 'waiting', COALESCE(c.waiting, 0),
        'rendered', COALESCE(r.rendered, 0), 'reviewed', COALESCE(r.reviewed, 0),
        'approved', COALESCE(r.approved, 0)
    ) AS counts
    FROM scopes s
    LEFT JOIN scan_counts sc USING (kind, key)
    LEFT JOIN candidate_counts c USING (kind, key)
    LEFT JOIN run_counts r USING (kind, key)
), milestones AS (
    SELECT r.id, r.created_at, rendered.first_render, reviewed.first_review
    FROM scoped_runs m JOIN runs r ON r.id = m.run_id
    LEFT JOIN LATERAL (
        SELECT min(created_at) AS first_render FROM clip_revisions WHERE run_id = r.id
    ) rendered ON true
    LEFT JOIN LATERAL (
        SELECT min(created_at) AS first_review FROM reviews WHERE run_id = r.id
    ) reviewed ON true
    WHERE m.kind = 'current'
), measures AS (
    SELECT 'pick_to_queue' AS metric, extract(epoch FROM queued_at - picked_at) * 1000 AS ms
    FROM candidates WHERE kind = 'current'
    UNION ALL SELECT 'first_render', extract(epoch FROM first_render - created_at) * 1000
    FROM milestones
    UNION ALL SELECT 'first_review', extract(epoch FROM first_review - first_render) * 1000
    FROM milestones
    UNION ALL SELECT 'scan_elapsed', scan_elapsed_ms
    FROM scans WHERE is_current AND finished_at IS NOT NULL
), timings AS (
    SELECT names.metric, count(m.ms) AS samples,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY m.ms) AS median_ms,
           percentile_cont(0.9) WITHIN GROUP (ORDER BY m.ms) AS p90_ms
    FROM (VALUES ('pick_to_queue'), ('first_render'), ('first_review'), ('scan_elapsed')) names(metric)
    LEFT JOIN measures m ON m.metric = names.metric AND m.ms >= 0
    GROUP BY names.metric
), stages AS (
    SELECT j.stage, count(*) FILTER (WHERE j.status = 'failed') AS failed,
           count(*) FILTER (WHERE j.attempts > 1) AS retried
    FROM milestones m JOIN jobs j ON j.run_id = m.id GROUP BY j.stage
), states AS (
    SELECT state, count(*) AS amount FROM scans WHERE is_current GROUP BY state
), gaps AS (
    SELECT COALESCE(gap->>'reason', 'unknown') AS reason,
           sum((gap->>'end_ms')::bigint - (gap->>'start_ms')::bigint) AS duration_ms
    FROM scans CROSS JOIN LATERAL jsonb_array_elements(scans.gaps) gap
    WHERE is_current GROUP BY 1
)
SELECT
    (SELECT counts FROM figures WHERE kind = 'current') AS current,
    (SELECT counts FROM figures WHERE kind = 'previous') AS previous,
    (SELECT jsonb_agg(counts || jsonb_build_object('date', key) ORDER BY key)
     FROM figures WHERE kind = 'day') AS daily,
    (SELECT COALESCE(jsonb_agg(counts || jsonb_build_object(
        'profile_id', NULLIF(f.key, ''), 'name', COALESCE(p.name, 'Unassigned')
     ) ORDER BY p.name, f.key), '[]'::jsonb)
     FROM figures f LEFT JOIN streamer_profiles p ON p.id = f.key WHERE f.kind = 'streamer') AS streamers,
    (SELECT COALESCE(jsonb_object_agg(state, amount), '{}'::jsonb) FROM states) AS scan_states,
    (SELECT COALESCE(jsonb_agg(to_jsonb(gaps) ORDER BY duration_ms DESC), '[]'::jsonb) FROM gaps) AS gaps,
    (SELECT COALESCE(jsonb_agg(to_jsonb(stages) ORDER BY stage), '[]'::jsonb) FROM stages) AS stages,
    (SELECT jsonb_object_agg(metric, to_jsonb(timings) - 'metric') FROM timings) AS timings

from typing import Literal

from pydantic import BaseModel

from clip_factory.infrastructure.database import Database

FIGURES_SQL = """
WITH recordings AS (
    SELECT id FROM recording_scans
    WHERE state IN ('ready', 'no_candidates')
       OR (state = 'partial' AND coverage <> '[]'::jsonb)
), candidates AS (
    SELECT candidate.id, candidate.picked_at, candidate.run_id
    FROM scan_candidates candidate
    JOIN recordings ON recordings.id = candidate.scan_id
    -- A rescan retires picks that made nothing and offers their window again, so they no longer count.
    WHERE candidate.state <> 'retired'
), linked_runs AS (
    SELECT DISTINCT run_id FROM candidates WHERE run_id IS NOT NULL
), clips AS (
    SELECT linked_runs.run_id, verdict.action
    FROM linked_runs
    JOIN LATERAL (
        SELECT id FROM clip_revisions
        WHERE run_id = linked_runs.run_id
        ORDER BY revision DESC LIMIT 1
    ) latest ON true
    LEFT JOIN LATERAL (
        SELECT action FROM reviews
        WHERE run_id = linked_runs.run_id AND revision_id = latest.id
        ORDER BY id DESC LIMIT 1
    ) verdict ON true
)
SELECT
    (SELECT count(*) FROM recordings) AS recordings,
    (SELECT count(*) FROM candidates) AS candidates,
    (SELECT count(*) FROM candidates WHERE picked_at IS NOT NULL) AS picked_candidates,
    count(*) AS clips,
    count(action) AS reviewed_clips,
    count(*) FILTER (WHERE action = 'approve') AS approved_clips
FROM clips
"""


class QualityFigures(BaseModel):
    scope: Literal["recording_scans"] = "recording_scans"
    recordings: int
    candidates: int
    picked_candidates: int
    clips: int
    reviewed_clips: int
    approved_clips: int
    pick_rate: float | None
    approval_rate: float | None
    clips_per_recording: float | None


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def quality_figures(database: Database) -> QualityFigures:
    with database.connection() as connection:
        counts = connection.execute(FIGURES_SQL).fetchone()
    assert counts is not None
    return QualityFigures(
        **counts,
        pick_rate=_ratio(counts["picked_candidates"], counts["candidates"]),
        approval_rate=_ratio(counts["approved_clips"], counts["reviewed_clips"]),
        clips_per_recording=_ratio(counts["clips"], counts["recordings"]),
    )

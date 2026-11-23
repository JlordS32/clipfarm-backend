from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from clip_factory.infrastructure.database import Database

OVERVIEW_SQL = Path(__file__).with_name("overview.sql").read_text(encoding="utf-8")


class Counts(BaseModel):
    scans: int
    recordings: int
    covered_ms: int
    planned_ms: int
    candidates: int
    picked: int
    queued: int
    rendered: int
    reviewed: int
    approved: int
    waiting: int


class Day(Counts):
    date: date


class Streamer(Counts):
    profile_id: str | None
    name: str


class Timing(BaseModel):
    samples: int
    median_ms: float | None
    p90_ms: float | None


class Stage(BaseModel):
    stage: str
    failed: int
    retried: int


class Gap(BaseModel):
    reason: str
    duration_ms: int


class AnalyticsOverview(BaseModel):
    current: Counts
    previous: Counts
    daily: list[Day]
    streamers: list[Streamer]
    scan_states: dict[str, int]
    gaps: list[Gap]
    stages: list[Stage]
    timings: dict[str, Timing]


def analytics_overview(
    database: Database,
    start: date,
    end: date,
    zone: ZoneInfo,
    provider: str | None,
    profile_id: str | None,
) -> AnalyticsOverview:
    previous = start - timedelta(days=(end - start).days)
    with database.connection() as connection:
        row = connection.execute(
            OVERVIEW_SQL,
            {
                "previous": datetime.combine(previous, time.min, zone),
                "start": datetime.combine(start, time.min, zone),
                "end": datetime.combine(end, time.min, zone),
                "start_date": start,
                "day_count": (end - start).days,
                "timezone": zone.key,
                "provider": provider,
                "profile_id": profile_id,
            },
        ).fetchone()
    return AnalyticsOverview.model_validate(row)

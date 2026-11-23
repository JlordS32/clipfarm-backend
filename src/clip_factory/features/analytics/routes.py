from datetime import date
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Query

from clip_factory.infrastructure.database import Database

from .overview import AnalyticsOverview, analytics_overview

MAX_RANGE_DAYS = 366


def register_analytics_routes(app: FastAPI, database: Database) -> None:
    @app.get("/v1/analytics/overview")
    def get_overview(
        start: date,
        end: date,
        timezone: Annotated[str, Query(max_length=100)] = "UTC",
        provider: Literal["youtube", "twitch"] | None = None,
        profile_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> AnalyticsOverview:
        range_days = (end - start).days
        if not 1 <= range_days <= MAX_RANGE_DAYS or (start - date.min).days <= range_days:
            raise HTTPException(422, "Select a date range of 1 to 366 days")
        try:
            zone = ZoneInfo(timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise HTTPException(422, "Unknown analytics timezone") from None
        return analytics_overview(database, start, end, zone, provider, profile_id)

from datetime import datetime

from psycopg import Connection

from .policy import QueuePolicy
from .records import Row


def eligible_media_stages(
    connection: Connection[Row], policy: QueuePolicy, observed_at: datetime
) -> list[str]:
    counts = connection.execute(
        "SELECT count(*) FILTER (WHERE stage='prepare') AS prepare, "
        "count(*) FILTER (WHERE stage='render') AS render, count(*) AS media "
        "FROM jobs WHERE status='running' AND stage IN ('prepare','render') "
        "AND lease_until>%s",
        (observed_at,),
    ).fetchone()
    assert counts is not None
    if counts["media"] >= policy.max_running_media:
        return []
    return [
        stage
        for stage, maximum in (
            ("prepare", policy.max_running_prepare),
            ("render", policy.max_running_render),
        )
        if counts[stage] < maximum
    ]

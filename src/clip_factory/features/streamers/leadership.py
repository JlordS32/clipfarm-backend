from __future__ import annotations

from typing import Any
from uuid import uuid4

from psycopg import Connection

from clip_factory.infrastructure.database import Database

from .contracts import OwnershipLost

STREAMERS_LOCK = 73120351


def require_leadership(connection: Connection[dict[str, Any]], owner: str, token: str) -> None:
    row = connection.execute(
        "SELECT 1 FROM observer_leadership WHERE id=1 AND owner_id=%s AND token=%s "
        "AND lease_until>clock_timestamp() FOR UPDATE",
        (owner, token),
    ).fetchone()
    if row is None:
        raise OwnershipLost("Observer leadership lease is no longer current")


def acquire_leadership(database: Database, owner: str, seconds: int) -> str | None:
    if not owner or len(owner) > 200:
        raise ValueError("Bounded observer owner identity required")
    token = str(uuid4())
    with database.connection() as connection:
        row = connection.execute(
            "UPDATE observer_leadership SET owner_id=%s,token=%s,"
            "lease_until=clock_timestamp()+make_interval(secs=>%s),updated_at=clock_timestamp() "
            "WHERE id=1 AND (lease_until IS NULL OR lease_until<=clock_timestamp()) RETURNING token",
            (owner, token, seconds),
        ).fetchone()
        return str(row["token"]) if row else None


def renew_leadership(database: Database, owner: str, token: str, seconds: int) -> bool:
    with database.connection() as connection:
        return (
            connection.execute(
                "UPDATE observer_leadership SET lease_until=clock_timestamp()+make_interval(secs=>%s),"
                "updated_at=clock_timestamp() WHERE id=1 AND owner_id=%s AND token=%s "
                "AND lease_until>clock_timestamp() RETURNING id",
                (seconds, owner, token),
            ).fetchone()
            is not None
        )


def release_leadership(database: Database, owner: str, token: str) -> bool:
    with database.connection() as connection:
        return (
            connection.execute(
                "UPDATE observer_leadership SET lease_until=NULL,owner_id=NULL,token=NULL "
                "WHERE id=1 AND owner_id=%s AND token=%s RETURNING id",
                (owner, token),
            ).fetchone()
            is not None
        )


def validate_capture_lease(
    connection: Connection[dict[str, Any]], session_id: str, lease_token: str
) -> bool:
    # Preserve FK readers in a caller's outer transaction while serializing lease updates.
    return (
        connection.execute(
            "SELECT id FROM capture_sessions WHERE id=%s AND lease_token=%s "
            "AND lease_until>clock_timestamp() AND state IN ('recording','draining') FOR NO KEY UPDATE",
            (session_id, lease_token),
        ).fetchone()
        is not None
    )

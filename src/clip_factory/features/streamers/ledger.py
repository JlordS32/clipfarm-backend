from typing import Any

from psycopg import Connection

Row = dict[str, Any]


class CaptureSessionLedger:
    """Capture-session lifecycle access that capture retention runs inside its own transaction."""

    def lock_retired(self, connection: Connection[Row], session_id: str) -> bool:
        return (
            connection.execute(
                "SELECT id FROM capture_sessions WHERE id=%s AND state='ended' "
                "AND (lease_until IS NULL OR lease_until<=clock_timestamp()) FOR UPDATE",
                (session_id,),
            ).fetchone()
            is not None
        )

    def current_epoch(self, connection: Connection[Row], session_id: str) -> int | None:
        row = connection.execute(
            "SELECT epoch FROM capture_sessions WHERE id=%s", (session_id,)
        ).fetchone()
        return None if row is None else int(row["epoch"])

    def mark_raw_cleaned(self, connection: Connection[Row], session_id: str) -> None:
        connection.execute(
            "UPDATE capture_sessions SET raw_cleanup_at=now() WHERE id=%s", (session_id,)
        )

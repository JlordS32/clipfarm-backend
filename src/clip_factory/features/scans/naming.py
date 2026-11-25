from typing import Any

from psycopg import Connection


def recording_display_name(connection: Connection[dict[str, Any]], scan_id: str) -> str | None:
    """The name the owner gave a recording, else its source creator, as Night Studio shows it."""
    row = connection.execute(
        "SELECT COALESCE(NULLIF(trim(name),''),NULLIF(trim(creator),'')) AS title "
        "FROM recording_scans WHERE id=%s AND deleted_at IS NULL",
        (scan_id,),
    ).fetchone()
    return row["title"] if row else None

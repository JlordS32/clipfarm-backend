from typing import Any

from psycopg import Connection

from clip_factory.features.processing import ClipLayoutPreference


def recording_clip_layout(
    connection: Connection[dict[str, Any]], scan_id: str
) -> ClipLayoutPreference | None:
    # A worker can start a new stage process before the API applies the additive migration.
    row = connection.execute(
        "SELECT to_jsonb(recording_scans)->>'clip_layout' AS clip_layout "
        "FROM recording_scans WHERE id=%s AND deleted_at IS NULL",
        (scan_id,),
    ).fetchone()
    return row["clip_layout"] if row else None

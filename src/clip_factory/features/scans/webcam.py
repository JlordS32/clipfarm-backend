from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.processing import NormalizedRectangle, RecordingBoxOrigin

Row = dict[str, Any]
RECORDING_OF_RUN = "SELECT scan_id FROM scan_candidates WHERE run_id=%s"


def recording_webcam_box(
    connection: Connection[Row], run_id: str
) -> tuple[NormalizedRectangle, RecordingBoxOrigin] | None:
    """The webcam box of the recording this clip was picked from, or None for clips without a recording or box."""
    row = connection.execute(
        "SELECT webcam_box,webcam_box_origin FROM recording_scans WHERE webcam_box IS NOT NULL "
        "AND deleted_at IS NULL AND id=(" + RECORDING_OF_RUN + " LIMIT 1)",
        (run_id,),
    ).fetchone()
    if row is None:
        return None
    return NormalizedRectangle.model_validate(row["webcam_box"]), row["webcam_box_origin"]


def remember_detected_webcam_box(
    connection: Connection[Row], run_id: str, box: NormalizedRectangle
) -> None:
    """Keep the first box detected for a recording. It never replaces a box already set, least of all the owner's."""
    connection.execute(
        "UPDATE recording_scans SET webcam_box=%s,webcam_box_origin='detected',updated_at=now() "
        "WHERE webcam_box IS NULL AND deleted_at IS NULL AND id IN (" + RECORDING_OF_RUN + ")",
        (Jsonb(box.model_dump()), run_id),
    )

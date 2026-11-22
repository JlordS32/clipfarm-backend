import json

from clip_factory.features.processing import (
    FRAMING_ESTIMATOR_ID,
    FramingPlan,
    NormalizedRectangle,
    RecordingBoxOrigin,
)
from clip_factory.features.scans import recording_webcam_box, remember_detected_webcam_box
from clip_factory.features.storage import ArtifactStore
from clip_factory.infrastructure.database import Database

RECENT_PACKETS = 20
REMEMBERED_BOXES = 3
# Boxes within this many normalized units of one another are the same cam position.
SAME_BOX_TOLERANCE = 0.01


def remembered_webcam_boxes(
    db: Database, store: ArtifactStore, creator: str
) -> list[NormalizedRectangle]:
    """Webcam boxes found for this creator by the current estimator on recent clips, newest first. A streamer's cam
    does not move within a stream, so these let a clip with no visible face reuse a box found confidently before; the
    estimator still checks each box's border in the new footage. Face-based rectangles from older estimators are left
    out because they are guesses around a face, not the cam's border."""
    if not creator:
        return []
    with db.connection() as connection:
        rows = connection.execute(
            "SELECT context->>'packet_artifact_id' AS packet FROM runs "
            "WHERE source_metadata->'credit'->>'creator'=%s AND context ? 'packet_artifact_id' "
            "AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT %s",
            (creator, RECENT_PACKETS),
        ).fetchall()
    boxes: list[NormalizedRectangle] = []
    for row in rows:
        try:
            framing = json.loads(store.path_for(row["packet"]).read_text(encoding="utf-8")).get(
                "framing"
            )
            plan = FramingPlan.model_validate(framing) if framing else None
        except (OSError, ValueError):
            continue
        if (
            plan is None
            or not plan.supported
            or plan.producer != FRAMING_ESTIMATOR_ID
            or plan.webcam_rect is None
        ):
            continue
        box = plan.webcam_rect
        if all(
            max(
                abs(box.x - seen.x),
                abs(box.y - seen.y),
                abs(box.width - seen.width),
                abs(box.height - seen.height),
            )
            > SAME_BOX_TOLERANCE
            for seen in boxes
        ):
            boxes.append(box)
        if len(boxes) == REMEMBERED_BOXES:
            break
    return boxes


def recording_box(
    db: Database, run_id: str
) -> tuple[NormalizedRectangle, RecordingBoxOrigin] | None:
    with db.connection() as connection:
        return recording_webcam_box(connection, run_id)


def remember_recording_box(db: Database, run_id: str, box: NormalizedRectangle) -> None:
    with db.connection() as connection:
        remember_detected_webcam_box(connection, run_id, box)

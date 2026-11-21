from itertools import pairwise
from pathlib import Path
from typing import Any

from .contracts import SEGMENT_GAP_TOLERANCE_MS, ClosedSegment, WindowUnavailable, session_key


def managed_path(root: Path, session_id: str, path: Path) -> Path:
    managed_root = root.resolve()
    session_root = (managed_root / session_key(session_id)).resolve()
    resolved = path.resolve()
    if (
        session_root.parent != managed_root
        or not resolved.is_relative_to(session_root)
        or resolved == session_root
    ):
        raise ValueError("Segment is outside its capture session")
    if path.is_symlink():
        raise ValueError("Capture segments cannot be symbolic links")
    return resolved


def segment_from_row(root: Path, row: dict[str, Any]) -> ClosedSegment:
    return ClosedSegment(
        session_id=row["session_id"],
        epoch=row["epoch"],
        sequence=row["sequence"],
        start_ms=row["start_ms"],
        end_ms=row["end_ms"],
        path=managed_path(root, row["session_id"], root / row["relative_path"]),
        anchor_utc=row["anchor_utc"],
        size_bytes=row["size_bytes"],
    )


def contiguous_window(
    segments: list[ClosedSegment], start_ms: int, end_ms: int
) -> list[ClosedSegment]:
    chosen = sorted(
        (
            segment
            for segment in segments
            if segment.end_ms > start_ms and segment.start_ms < end_ms
        ),
        key=lambda segment: segment.start_ms,
    )
    if not chosen or chosen[0].start_ms > start_ms or chosen[-1].end_ms < end_ms:
        raise WindowUnavailable("Window is incomplete or expired")
    epoch = chosen[0].epoch
    for left, right in pairwise(chosen):
        if (
            right.session_id != left.session_id
            or right.epoch != epoch
            or abs(right.start_ms - left.end_ms) > SEGMENT_GAP_TOLERANCE_MS
            or right.sequence != left.sequence + 1
        ):
            raise WindowUnavailable("Window crosses a missing segment or reconnect epoch")
    if any(not segment.path.is_file() for segment in chosen):
        raise WindowUnavailable("Window media is unavailable")
    return chosen

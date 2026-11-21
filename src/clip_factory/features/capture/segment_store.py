from pathlib import Path

from clip_factory.infrastructure.database import Database

from .contracts import CapturePolicy, CapturePressure, ClosedSegment, session_key
from .fencing import LeaseFence, require_lease
from .segments import managed_path, segment_from_row


class SegmentStore:
    def __init__(
        self, database: Database, root: Path, policy: CapturePolicy, fence: LeaseFence
    ) -> None:
        self.db = database
        self.root = root.resolve()
        self.policy = policy
        self.fence = fence

    def append(self, segment: ClosedSegment, lease_token: str) -> None:
        path = managed_path(self.root, segment.session_id, segment.path)
        if not path.is_file() or path.stat().st_size != segment.size_bytes:
            raise ValueError("Closed segment bytes do not match its manifest")
        if segment.size_bytes > self.policy.max_segment_bytes:
            raise CapturePressure("Closed segment exceeds the configured byte limit")
        relative = path.relative_to(self.root).as_posix()
        values = (
            segment.session_id,
            segment.epoch,
            segment.sequence,
            segment.start_ms,
            segment.end_ms,
            relative,
            segment.anchor_utc,
            segment.size_bytes,
        )
        with self.db.connection() as connection:
            require_lease(self.fence, connection, segment.session_id, lease_token)
            previous = connection.execute(
                "SELECT * FROM capture_segments WHERE session_id=%s AND epoch=%s AND sequence=%s",
                values[:3],
            ).fetchone()
            if previous is not None:
                if segment_from_row(self.root, previous) != segment or previous["deleted_at"]:
                    raise ValueError("Segment identity cannot overwrite existing media")
                return
            overlaps = connection.execute(
                "SELECT 1 FROM capture_segments WHERE session_id=%s "
                "AND start_ms<%s AND end_ms>%s LIMIT 1",
                (segment.session_id, segment.end_ms, segment.start_ms),
            ).fetchone()
            if overlaps:
                raise ValueError("Capture timeline overlaps an existing segment")
            connection.execute(
                "INSERT INTO capture_segments(session_id,epoch,sequence,start_ms,end_ms,"
                "relative_path,anchor_utc,size_bytes) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
                values,
            )

    def list_segments(self, session_id: str) -> list[ClosedSegment]:
        session_key(session_id)
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM capture_segments WHERE session_id=%s AND deleted_at IS NULL "
                "ORDER BY start_ms,epoch,sequence",
                (session_id,),
            ).fetchall()
        return [segment_from_row(self.root, row) for row in rows]

    def latest_end_ms(self, session_id: str) -> int:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(max(end_ms),0) AS latest FROM capture_segments WHERE session_id=%s",
                (session_key(session_id),),
            ).fetchone()
        assert row is not None
        return int(row["latest"])

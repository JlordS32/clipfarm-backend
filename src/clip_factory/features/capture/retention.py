from pathlib import Path
from typing import Any

from psycopg import Connection

from clip_factory.infrastructure.database import Database

from .contracts import MILLISECONDS_PER_SECOND, CapturePolicy, session_key
from .fencing import LeaseFence, SessionLedger, require_lease
from .segments import managed_path

Row = dict[str, Any]
SEGMENT_GLOB = "segment-*.mkv"
CLOSED_MANIFEST = "closed.csv"


def _segments_with_pins(connection: Connection[Row], session_id: str) -> list[Row]:
    return connection.execute(
        "SELECT s.*,EXISTS(SELECT 1 FROM capture_windows w WHERE w.session_id=s.session_id "
        "AND w.state='pending' AND w.start_ms<s.end_ms AND w.end_ms>s.start_ms) AS pinned "
        "FROM capture_segments s WHERE s.session_id=%s AND s.deleted_at IS NULL "
        "ORDER BY s.start_ms",
        (session_id,),
    ).fetchall()


def _mark_deleted(connection: Connection[Row], session_id: str, row: Row) -> None:
    connection.execute(
        "UPDATE capture_segments SET deleted_at=now() WHERE session_id=%s "
        "AND epoch=%s AND sequence=%s",
        (session_id, row["epoch"], row["sequence"]),
    )


def _registered_paths(connection: Connection[Row], session_id: str) -> set[str]:
    return {
        row["relative_path"]
        for row in connection.execute(
            "SELECT relative_path FROM capture_segments WHERE session_id=%s AND deleted_at IS NULL",
            (session_id,),
        ).fetchall()
    }


def _unlink_all(paths: list[Path]) -> None:
    for path in paths:
        path.unlink(missing_ok=True)


class CaptureRetention:
    """Rolling, retired and orphan media reclamation.

    Segment rows are marked deleted inside a transaction and their files are unlinked only after
    it commits, so a rollback never leaves live rows pointing at missing media.
    """

    def __init__(
        self,
        database: Database,
        root: Path,
        policy: CapturePolicy,
        fence: LeaseFence,
        ledger: SessionLedger,
    ) -> None:
        self.db = database
        self.root = root.resolve()
        self.policy = policy
        self.fence = fence
        self.ledger = ledger

    def cleanup(self, session_id: str, lease_token: str) -> Row:
        doomed: list[Path] = []
        with self.db.connection() as connection:
            require_lease(self.fence, connection, session_id, lease_token)
            expired = connection.execute(
                "UPDATE capture_windows SET state='expired',reason='postroll_or_materializer_timeout',"
                "updated_at=now() WHERE session_id=%s AND state='pending' "
                "AND updated_at<now()-(%s*interval '1 second') RETURNING candidate_key",
                (session_id, self.policy.window_max_age_seconds),
            ).fetchall()
            rows = _segments_with_pins(connection, session_id)
            total = sum(row["size_bytes"] for row in rows)
            latest = max((row["end_ms"] for row in rows), default=0)
            cutoff = latest - self.policy.rolling_seconds * MILLISECONDS_PER_SECOND
            for row in rows:
                if row["pinned"] or (row["end_ms"] > cutoff and total <= self.policy.max_bytes):
                    continue
                doomed.append(self._row_path(session_id, row))
                _mark_deleted(connection, session_id, row)
                total -= row["size_bytes"]
        _unlink_all(doomed)
        return {
            "removed_segments": len(doomed),
            "remaining_bytes": total,
            "pressure": total > self.policy.max_bytes,
            "expired_windows": len(expired),
        }

    def cleanup_retired(self, session_id: str) -> Row:
        doomed: list[Path] = []
        with self.db.connection() as connection:
            if not self.ledger.lock_retired(connection, session_key(session_id)):
                return {"removed_segments": 0, "removed_orphans": 0, "retired": False}
            expired = connection.execute(
                "UPDATE capture_windows SET state='expired',reason='retired_window_timeout',"
                "updated_at=now() WHERE session_id=%s AND state='pending' "
                "AND created_at<now()-(%s*interval '1 second') RETURNING candidate_key",
                (session_id, self.policy.window_max_age_seconds),
            ).fetchall()
            for row in _segments_with_pins(connection, session_id):
                if not row["pinned"]:
                    doomed.append(self._row_path(session_id, row))
                    _mark_deleted(connection, session_id, row)

        # Files are reclaimed under a fresh retired lock so a revived session cannot race the sweep.
        orphaned = 0
        with self.db.connection() as connection:
            if self.ledger.lock_retired(connection, session_id):
                _unlink_all(doomed)
                retained = _registered_paths(connection, session_id)
                session_root = self.root / session_id
                for path in session_root.glob(f"*/{SEGMENT_GLOB}"):
                    checked = managed_path(self.root, session_id, path)
                    if checked.relative_to(self.root).as_posix() not in retained:
                        checked.unlink(missing_ok=True)
                        orphaned += 1
                for path in session_root.glob(f"*/{CLOSED_MANIFEST}"):
                    managed_path(self.root, session_id, path).unlink(missing_ok=True)
                pending = connection.execute(
                    "SELECT 1 FROM capture_windows WHERE session_id=%s AND state='pending' LIMIT 1",
                    (session_id,),
                ).fetchone()
                if pending is None and self._physical_bytes(session_id) == 0:
                    self.ledger.mark_raw_cleaned(connection, session_id)
        return {
            "removed_segments": len(doomed),
            "removed_orphans": orphaned,
            "expired_windows": len(expired),
            "retired": True,
        }

    def cleanup_orphans(self, session_id: str, current_epoch: int, lease_token: str) -> Row:
        orphans: list[Path] = []
        manifests: list[Path] = []
        with self.db.connection() as connection:
            require_lease(self.fence, connection, session_id, lease_token)
            epoch = self.ledger.current_epoch(connection, session_id)
            if current_epoch < 0 or epoch != current_epoch:
                raise ValueError("Orphan cleanup must match the current recorder epoch")
            registered = _registered_paths(connection, session_id)
            session_root = self.root / session_id
            for directory in session_root.iterdir() if session_root.is_dir() else ():
                if not directory.name.isdecimal() or int(directory.name) >= current_epoch:
                    continue
                if directory.is_symlink() or not directory.is_dir():
                    raise ValueError("Capture epoch must be a managed directory")
                for path in directory.glob(SEGMENT_GLOB):
                    checked = managed_path(self.root, session_id, path)
                    if checked.relative_to(self.root).as_posix() not in registered:
                        orphans.append(checked)
                manifests.append(managed_path(self.root, session_id, directory / CLOSED_MANIFEST))
        _unlink_all(orphans + manifests)
        physical = self._physical_bytes(session_id)
        return {
            "removed_orphans": len(orphans),
            "physical_bytes": physical,
            "pressure": physical > self.policy.max_bytes,
        }

    def status_many(self, session_ids: list[str]) -> dict[str, Row]:
        keys = [session_key(session_id) for session_id in session_ids]
        with self.db.connection() as connection:
            segments = connection.execute(
                "SELECT session_id,count(*) AS count,COALESCE(sum(size_bytes),0) AS bytes,"
                "min(start_ms) AS earliest_ms,max(end_ms) AS latest_ms FROM capture_segments "
                "WHERE session_id=ANY(%s) AND deleted_at IS NULL GROUP BY session_id",
                (keys,),
            ).fetchall()
            windows = connection.execute(
                "SELECT session_id,state,count(*) AS count FROM capture_windows "
                "WHERE session_id=ANY(%s) GROUP BY session_id,state ORDER BY session_id,state",
                (keys,),
            ).fetchall()

        # Sessions without media still report the same aggregate shape.
        status: dict[str, Row] = {
            key: {
                "segments": {"count": 0, "bytes": 0, "earliest_ms": None, "latest_ms": None},
                "windows": [],
            }
            for key in keys
        }
        for row in segments:
            status[row.pop("session_id")]["segments"] = row
        for row in windows:
            status[row.pop("session_id")]["windows"].append(row)
        return status

    def _row_path(self, session_id: str, row: Row) -> Path:
        return managed_path(self.root, session_id, self.root / row["relative_path"])

    def _physical_bytes(self, session_id: str) -> int:
        session_root = self.root / session_id
        return sum(
            managed_path(self.root, session_id, path).stat().st_size
            for path in session_root.glob(f"*/{SEGMENT_GLOB}")
        )

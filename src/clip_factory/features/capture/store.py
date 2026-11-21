import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database

from .contracts import (
    CaptureLeaseLost,
    CapturePolicy,
    CapturePressure,
    ClosedSegment,
    WindowUnavailable,
    session_key,
)
from .segments import contiguous_window, managed_path, segment_from_row

Row = dict[str, Any]
LeaseFence = Callable[[Connection[Row], str, str], bool]
MAXIMUM_EVIDENCE_BYTES = 16384
MAXIMUM_CANDIDATE_KEY_LENGTH = 200
DEFAULT_RETIRED_BATCH_SIZE = 100
MAXIMUM_RETIRED_BATCH_SIZE = 1000


class CaptureStore:
    def __init__(
        self, database: Database, root: Path, policy: CapturePolicy, fence: LeaseFence
    ) -> None:
        self.db = database
        self.root = root.resolve()
        self.policy = policy
        self.fence = fence

    def _check(self, connection: Connection[Row], session_id: str, lease_token: str) -> None:
        session_key(session_id)
        if not self.fence(connection, session_id, lease_token):
            raise CaptureLeaseLost("Recorder lease is no longer active")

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
            self._check(connection, segment.session_id, lease_token)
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

    def pin_window(
        self,
        session_id: str,
        candidate_key: str,
        start_ms: int,
        end_ms: int,
        lease_token: str,
        evidence: Row | None = None,
    ) -> None:
        if (
            not candidate_key
            or len(candidate_key) > MAXIMUM_CANDIDATE_KEY_LENGTH
            or start_ms < 0
            or end_ms <= start_ms
            or end_ms - start_ms > self.policy.max_window_seconds * 1000
        ):
            raise ValueError("Invalid candidate window")
        evidence = evidence or {}
        if len(json.dumps(evidence).encode()) > MAXIMUM_EVIDENCE_BYTES:
            raise ValueError("Candidate evidence exceeds its budget")
        with self.db.connection() as connection:
            self._check(connection, session_id, lease_token)
            previous = connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND candidate_key=%s",
                (session_id, candidate_key),
            ).fetchone()
            if previous:
                if (previous["start_ms"], previous["end_ms"], previous["evidence"]) != (
                    start_ms,
                    end_ms,
                    evidence,
                ):
                    raise ValueError("Candidate identity already belongs to another window")
                return
            count = connection.execute(
                "SELECT count(*) FILTER(WHERE candidate_key NOT LIKE 'analysis-%%') AS total,"
                "count(*) FILTER(WHERE candidate_key LIKE 'analysis-%%') AS analyses "
                "FROM capture_windows WHERE session_id=%s AND state='pending'",
                (session_id,),
            ).fetchone()
            assert count is not None
            if (candidate_key.startswith("analysis-") and count["analyses"] >= 1) or (
                not candidate_key.startswith("analysis-")
                and count["total"] >= self.policy.max_pending_windows
            ):
                raise CapturePressure("Pending candidate capacity is exhausted")
            connection.execute(
                "INSERT INTO capture_windows(session_id,candidate_key,start_ms,end_ms,evidence) "
                "VALUES(%s,%s,%s,%s,%s)",
                (session_id, candidate_key, start_ms, end_ms, Jsonb(evidence)),
            )

    def pending_windows(self, session_id: str) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND state='pending' "
                "ORDER BY created_at,candidate_key",
                (session_key(session_id),),
            ).fetchall()

    def extend_window(
        self,
        session_id: str,
        candidate_key: str,
        end_ms: int,
        lease_token: str,
        evidence: Row | None = None,
    ) -> bool:
        if evidence is not None and len(json.dumps(evidence).encode()) > MAXIMUM_EVIDENCE_BYTES:
            raise ValueError("Candidate evidence exceeds its budget")
        with self.db.connection() as connection:
            self._check(connection, session_id, lease_token)
            row = connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND candidate_key=%s AND state='pending'",
                (session_id, candidate_key),
            ).fetchone()
            if row is None:
                return False
            if (
                end_ms < row["end_ms"]
                or end_ms - row["start_ms"] > self.policy.max_window_seconds * 1000
            ):
                raise ValueError("Merged candidate exceeds its bounded window")
            connection.execute(
                "UPDATE capture_windows SET end_ms=%s,evidence=%s,updated_at=now() "
                "WHERE session_id=%s AND candidate_key=%s",
                (
                    end_ms,
                    Jsonb(evidence if evidence is not None else row["evidence"]),
                    session_id,
                    candidate_key,
                ),
            )
            return True

    def window(self, session_id: str, candidate_key: str) -> list[ClosedSegment]:
        with self.db.connection() as connection:
            window = connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND candidate_key=%s",
                (session_key(session_id), candidate_key),
            ).fetchone()
        if window is None or window["state"] != "pending":
            raise WindowUnavailable("Candidate is unavailable or already released")
        return contiguous_window(
            self.list_segments(session_id), window["start_ms"], window["end_ms"]
        )

    def renew_window(self, session_id: str, candidate_key: str, lease_token: str) -> bool:
        with self.db.connection() as connection:
            self._check(connection, session_id, lease_token)
            return (
                connection.execute(
                    "UPDATE capture_windows SET updated_at=now() WHERE session_id=%s "
                    "AND candidate_key=%s AND state='pending' RETURNING candidate_key",
                    (session_id, candidate_key),
                ).fetchone()
                is not None
            )

    def release_window(
        self,
        session_id: str,
        candidate_key: str,
        lease_token: str,
        *,
        state: Literal["materialized", "missed", "expired", "discarded"] = "materialized",
        reason: str | None = None,
        source_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        with self.db.connection() as connection:
            self._check(connection, session_id, lease_token)
            connection.execute(
                "UPDATE capture_windows SET state=%s,reason=%s,source_id=%s,run_id=%s,updated_at=now() "
                "WHERE session_id=%s AND candidate_key=%s AND state='pending'",
                (state, reason, source_id, run_id, session_id, candidate_key),
            )

    def cleanup(self, session_id: str, lease_token: str) -> Row:
        removed = 0
        with self.db.connection() as connection:
            self._check(connection, session_id, lease_token)
            expired = connection.execute(
                "UPDATE capture_windows SET state='expired',reason='postroll_or_materializer_timeout',"
                "updated_at=now() WHERE session_id=%s AND state='pending' "
                "AND updated_at<now()-(%s*interval '1 second') RETURNING candidate_key",
                (session_id, self.policy.window_max_age_seconds),
            ).fetchall()
            rows = connection.execute(
                "SELECT s.*,EXISTS(SELECT 1 FROM capture_windows w WHERE w.session_id=s.session_id "
                "AND w.state='pending' AND w.start_ms<s.end_ms AND w.end_ms>s.start_ms) AS pinned "
                "FROM capture_segments s WHERE s.session_id=%s AND s.deleted_at IS NULL "
                "ORDER BY s.start_ms",
                (session_id,),
            ).fetchall()
            total = sum(row["size_bytes"] for row in rows)
            latest = max((row["end_ms"] for row in rows), default=0)
            cutoff = latest - self.policy.rolling_seconds * 1000
            for row in rows:
                if row["pinned"] or (row["end_ms"] > cutoff and total <= self.policy.max_bytes):
                    continue
                path = managed_path(self.root, session_id, self.root / row["relative_path"])
                path.unlink(missing_ok=True)
                connection.execute(
                    "UPDATE capture_segments SET deleted_at=now() WHERE session_id=%s "
                    "AND epoch=%s AND sequence=%s",
                    (session_id, row["epoch"], row["sequence"]),
                )
                total -= row["size_bytes"]
                removed += 1
        return {
            "removed_segments": removed,
            "remaining_bytes": total,
            "pressure": total > self.policy.max_bytes,
            "expired_windows": len(expired),
        }

    def status(self, session_id: str) -> Row:
        with self.db.connection() as connection:
            segments = connection.execute(
                "SELECT count(*) AS count,COALESCE(sum(size_bytes),0) AS bytes,"
                "min(start_ms) AS earliest_ms,max(end_ms) AS latest_ms "
                "FROM capture_segments WHERE session_id=%s AND deleted_at IS NULL",
                (session_key(session_id),),
            ).fetchone()
            windows = connection.execute(
                "SELECT state,count(*) AS count FROM capture_windows WHERE session_id=%s GROUP BY state",
                (session_id,),
            ).fetchall()
        return {"segments": segments, "windows": windows}

    def cleanup_retired(self, session_id: str) -> Row:
        removed = 0
        orphaned = 0
        with self.db.connection() as connection:
            session = connection.execute(
                "SELECT id FROM capture_sessions WHERE id=%s AND state='ended' "
                "AND (lease_until IS NULL OR lease_until<=clock_timestamp()) FOR UPDATE",
                (session_key(session_id),),
            ).fetchone()
            if session is None:
                return {"removed_segments": 0, "removed_orphans": 0, "retired": False}
            expired = connection.execute(
                "UPDATE capture_windows SET state='expired',reason='retired_window_timeout',"
                "updated_at=now() WHERE session_id=%s AND state='pending' "
                "AND created_at<now()-(%s*interval '1 second') RETURNING candidate_key",
                (session_id, self.policy.window_max_age_seconds),
            ).fetchall()
            rows = connection.execute(
                "SELECT s.*,EXISTS(SELECT 1 FROM capture_windows w WHERE w.session_id=s.session_id "
                "AND w.state='pending' AND w.start_ms<s.end_ms AND w.end_ms>s.start_ms) AS pinned "
                "FROM capture_segments s WHERE s.session_id=%s AND s.deleted_at IS NULL",
                (session_id,),
            ).fetchall()
            pinned = set()
            for row in rows:
                path = managed_path(self.root, session_id, self.root / row["relative_path"])
                if row["pinned"]:
                    pinned.add(path)
                    continue
                path.unlink(missing_ok=True)
                connection.execute(
                    "UPDATE capture_segments SET deleted_at=now() WHERE session_id=%s "
                    "AND epoch=%s AND sequence=%s",
                    (session_id, row["epoch"], row["sequence"]),
                )
                removed += 1
            session_root = self.root / session_id
            for path in session_root.glob("*/segment-*.mkv"):
                checked = managed_path(self.root, session_id, path)
                if checked not in pinned:
                    checked.unlink(missing_ok=True)
                    orphaned += 1
            for path in session_root.glob("*/closed.csv"):
                managed_path(self.root, session_id, path).unlink(missing_ok=True)
            pending = connection.execute(
                "SELECT 1 FROM capture_windows WHERE session_id=%s AND state='pending' LIMIT 1",
                (session_id,),
            ).fetchone()
            if pending is None and self._physical_bytes(session_id) == 0:
                connection.execute(
                    "UPDATE capture_sessions SET raw_cleanup_at=now() WHERE id=%s", (session_id,)
                )
        return {
            "removed_segments": removed,
            "removed_orphans": orphaned,
            "expired_windows": len(expired),
            "retired": True,
        }

    def retired_sessions(self, node_id: str, limit: int = DEFAULT_RETIRED_BATCH_SIZE) -> list[str]:
        if not node_id or not 1 <= limit <= MAXIMUM_RETIRED_BATCH_SIZE:
            raise ValueError("Retired cleanup requires a node and bounded batch size")
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT id FROM capture_sessions WHERE node_id=%s AND state='ended' "
                "AND raw_cleanup_at IS NULL AND (lease_until IS NULL OR lease_until<=clock_timestamp()) "
                "ORDER BY ended_at NULLS FIRST,created_at,id LIMIT %s",
                (node_id, limit),
            ).fetchall()
        return [row["id"] for row in rows]

    def cleanup_orphans(self, session_id: str, current_epoch: int, lease_token: str) -> Row:
        removed = 0
        with self.db.connection() as connection:
            self._check(connection, session_id, lease_token)
            session = connection.execute(
                "SELECT epoch FROM capture_sessions WHERE id=%s", (session_id,)
            ).fetchone()
            if session is None or session["epoch"] != current_epoch or current_epoch < 0:
                raise ValueError("Orphan cleanup must match the current recorder epoch")
            registered = {
                row["relative_path"]
                for row in connection.execute(
                    "SELECT relative_path FROM capture_segments WHERE session_id=%s AND deleted_at IS NULL",
                    (session_id,),
                ).fetchall()
            }
            session_root = self.root / session_id
            for directory in session_root.iterdir() if session_root.is_dir() else ():
                if not directory.name.isdecimal() or int(directory.name) >= current_epoch:
                    continue
                if directory.is_symlink() or not directory.is_dir():
                    raise ValueError("Capture epoch must be a managed directory")
                for path in directory.glob("segment-*.mkv"):
                    checked = managed_path(self.root, session_id, path)
                    if checked.relative_to(self.root).as_posix() not in registered:
                        checked.unlink(missing_ok=True)
                        removed += 1
                managed_path(self.root, session_id, directory / "closed.csv").unlink(
                    missing_ok=True
                )
            physical = self._physical_bytes(session_id)
        return {
            "removed_orphans": removed,
            "physical_bytes": physical,
            "pressure": physical > self.policy.max_bytes,
        }

    def _physical_bytes(self, session_id: str) -> int:
        session_root = self.root / session_id
        total = 0
        for path in session_root.glob("*/segment-*.mkv"):
            total += managed_path(self.root, session_id, path).stat().st_size
        return total

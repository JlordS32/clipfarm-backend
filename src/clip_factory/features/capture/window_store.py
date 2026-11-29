import json
from typing import Any, Literal

from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database
from clip_factory.limits import SIGNAL_EVIDENCE_MAX_BYTES

from .contracts import (
    MILLISECONDS_PER_SECOND,
    CandidateKind,
    CapturePolicy,
    CapturePressure,
    ClosedSegment,
    WindowUnavailable,
    session_key,
)
from .fencing import LeaseFence, require_lease
from .segment_store import SegmentStore
from .segments import contiguous_window

Row = dict[str, Any]
WindowRelease = Literal["materialized", "missed", "expired", "discarded"]


def _require_evidence_budget(evidence: Row) -> None:
    if len(json.dumps(evidence).encode()) > SIGNAL_EVIDENCE_MAX_BYTES:
        raise ValueError("Candidate evidence exceeds its budget")


class WindowStore:
    def __init__(
        self, database: Database, segments: SegmentStore, policy: CapturePolicy, fence: LeaseFence
    ) -> None:
        self.db = database
        self.segments = segments
        self.policy = policy
        self.fence = fence

    @property
    def max_window_ms(self) -> int:
        return self.policy.max_window_seconds * MILLISECONDS_PER_SECOND

    def pin(
        self,
        session_id: str,
        candidate_key: str,
        start_ms: int,
        end_ms: int,
        lease_token: str,
        evidence: Row | None = None,
    ) -> None:
        maximum_key_length = 200
        if (
            not candidate_key
            or len(candidate_key) > maximum_key_length
            or start_ms < 0
            or end_ms <= start_ms
            or end_ms - start_ms > self.max_window_ms
        ):
            raise ValueError("Invalid candidate window")
        evidence = evidence or {}
        _require_evidence_budget(evidence)
        with self.db.connection() as connection:
            require_lease(self.fence, connection, session_id, lease_token)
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

            # Analysis pins hold one reserved slot outside the candidate capacity.
            analysis_pattern = CandidateKind.ANALYSIS.prefix + "%"
            count = connection.execute(
                "SELECT count(*) FILTER(WHERE candidate_key NOT LIKE %s) AS total,"
                "count(*) FILTER(WHERE candidate_key LIKE %s) AS analyses "
                "FROM capture_windows WHERE session_id=%s AND state='pending'",
                (analysis_pattern, analysis_pattern, session_id),
            ).fetchone()
            assert count is not None
            if CandidateKind.ANALYSIS.owns(candidate_key):
                exhausted = count["analyses"] >= 1
            else:
                exhausted = count["total"] >= self.policy.max_pending_windows
            if exhausted:
                raise CapturePressure("Pending candidate capacity is exhausted")

            connection.execute(
                "INSERT INTO capture_windows(session_id,candidate_key,start_ms,end_ms,evidence) "
                "VALUES(%s,%s,%s,%s,%s)",
                (session_id, candidate_key, start_ms, end_ms, Jsonb(evidence)),
            )

    def pending(self, session_id: str, kind: CandidateKind | None = None) -> list[Row]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND state='pending' "
                "ORDER BY created_at,candidate_key",
                (session_key(session_id),),
            ).fetchall()
        if kind is None:
            return rows
        return [row for row in rows if kind.owns(row["candidate_key"])]

    def selected_since(self, session_id: str, since_ms: int) -> int:
        """Moments kept for clipping whose peak is at or after `since_ms`, whether or not still pinned."""
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT count(*) AS count FROM capture_windows WHERE session_id=%s "
                "AND evidence->>'selection'='selected' AND (evidence->>'anchor_ms')::bigint>=%s",
                (session_key(session_id), since_ms),
            ).fetchone()
        assert row is not None
        return int(row["count"])

    def extend(
        self,
        session_id: str,
        candidate_key: str,
        end_ms: int,
        lease_token: str,
        evidence: Row | None = None,
    ) -> bool:
        if evidence is not None:
            _require_evidence_budget(evidence)
        with self.db.connection() as connection:
            require_lease(self.fence, connection, session_id, lease_token)
            row = connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND candidate_key=%s AND state='pending'",
                (session_id, candidate_key),
            ).fetchone()
            if row is None:
                return False
            if end_ms < row["end_ms"] or end_ms - row["start_ms"] > self.max_window_ms:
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

    def segments_for(self, session_id: str, candidate_key: str) -> list[ClosedSegment]:
        with self.db.connection() as connection:
            window = connection.execute(
                "SELECT * FROM capture_windows WHERE session_id=%s AND candidate_key=%s",
                (session_key(session_id), candidate_key),
            ).fetchone()
        if window is None or window["state"] != "pending":
            raise WindowUnavailable("Candidate is unavailable or already released")
        return contiguous_window(
            self.segments.list_segments(session_id), window["start_ms"], window["end_ms"]
        )

    def renew(self, session_id: str, candidate_key: str, lease_token: str) -> bool:
        with self.db.connection() as connection:
            require_lease(self.fence, connection, session_id, lease_token)
            return (
                connection.execute(
                    "UPDATE capture_windows SET updated_at=now() WHERE session_id=%s "
                    "AND candidate_key=%s AND state='pending' RETURNING candidate_key",
                    (session_id, candidate_key),
                ).fetchone()
                is not None
            )

    def release(
        self,
        session_id: str,
        candidate_key: str,
        lease_token: str,
        *,
        state: WindowRelease = "materialized",
        reason: str | None = None,
        source_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        with self.db.connection() as connection:
            require_lease(self.fence, connection, session_id, lease_token)
            connection.execute(
                "UPDATE capture_windows SET state=%s,reason=%s,source_id=%s,run_id=%s,updated_at=now() "
                "WHERE session_id=%s AND candidate_key=%s AND state='pending'",
                (state, reason, source_id, run_id, session_id, candidate_key),
            )

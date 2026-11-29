import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.detection import KEPT_MOMENT_CLEARANCE_MS
from clip_factory.features.jobs import record_event
from clip_factory.features.layouts import ensure_layout_preference
from clip_factory.features.processing import ClipLayoutPreference, NormalizedRectangle
from clip_factory.features.providers import ChannelIdentity
from clip_factory.features.streamers import ensure_profile, lock_profiles
from clip_factory.infrastructure.database import Database

from .contracts import (
    ACTIVE_SCAN_STATES,
    DEFAULT_PAGE_SIZE,
    MILLISECONDS_PER_SECOND,
    CandidateWindow,
    ScanLeaseLost,
    ScanRequest,
    preview_url,
)
from .fusion import ScanFusion
from .listing import RecordingLibraryFilters, recording_library_query, scan_list_query

Row = dict[str, Any]
SCAN_ADMISSION_LOCK = 73120304
# Picks that a rescan keeps. Retired picks produced nothing usable, so their windows are free again.
KEPT_PICK_STATES = ("requested", "queued")
FusionBuilder = Callable[[Row, list[Row], list[tuple[int, int]]], ScanFusion | None]


@dataclass(frozen=True)
class ChunkOutcome:
    scanned_through_ms: int
    elapsed_ms: int
    detector_state: Row
    candidate_floor_ms: int
    covered: tuple[int, int] | None = None
    gap: tuple[int, int, str] | None = None
    open_window: CandidateWindow | None = None
    touched: tuple[CandidateWindow, ...] = ()
    # Per-second audio levels of the covered part of the chunk, keyed by the chunk start.
    levels: tuple[int, list[float]] | None = None


def _with_interval(intervals: list[list[int]], start_ms: int, end_ms: int) -> list[list[int]]:
    if intervals and intervals[-1][1] == start_ms:
        return [*intervals[:-1], [intervals[-1][0], end_ms]]
    return [*intervals, [start_ms, end_ms]]


def _scan_event(scan: Row) -> Row:
    return {"scan_id": scan["id"], "name": scan["name"] or scan["creator"] or scan["url"]}


class ScanStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    def create(self, request: ScanRequest, key: str, max_candidates: int, detector: Row) -> Row:
        with self.db.connection() as connection:
            inserted = connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,name,detector,"
                "max_candidates,source_quality) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT(idempotency_key) DO NOTHING RETURNING id",
                (
                    str(uuid4()),
                    key,
                    request.url,
                    request.model,
                    request.name,
                    Jsonb(detector),
                    max_candidates,
                    request.quality,
                ),
            ).fetchone()
            scan = connection.execute(
                "SELECT * FROM recording_scans WHERE idempotency_key=%s", (key,)
            ).fetchone()
            if inserted is not None and scan is not None:
                record_event(connection, None, "scan_created", _scan_event(scan))
        assert scan is not None
        if scan["deleted_at"] is not None:
            raise ValueError("Idempotency key belongs to a removed recording")
        initial_model = scan["initial_model"] or scan["model"]
        if (scan["url"], initial_model) != (request.url, request.model):
            raise ValueError("Idempotency key already belongs to a different scan")
        return scan

    def claim(self, worker_id: str, max_running: int, lease_seconds: int) -> Row | None:
        with self.db.connection() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (SCAN_ADMISSION_LOCK,))
            running = connection.execute(
                "SELECT count(*) AS count FROM recording_scans "
                "WHERE state='scanning' AND lease_until>clock_timestamp()"
            ).fetchone()
            assert running is not None
            if running["count"] >= max_running:
                return None
            # Expired scanning leases resume from their last committed chunk.
            return connection.execute(
                "UPDATE recording_scans SET state='scanning',worker_id=%s,lease_token=%s,"
                "lease_until=clock_timestamp()+(%s*interval '1 second'),updated_at=now() "
                "WHERE id=(SELECT id FROM recording_scans WHERE state='queued' OR "
                "(state='scanning' AND lease_until<=clock_timestamp()) "
                "ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1) RETURNING *",
                (worker_id, str(uuid4()), lease_seconds),
            ).fetchone()

    def _owned(self, connection: Connection[Row], scan_id: str, token: str) -> Row | None:
        return connection.execute(
            "SELECT * FROM recording_scans WHERE id=%s AND lease_token=%s AND state='scanning' "
            "AND lease_until>clock_timestamp() FOR UPDATE",
            (scan_id, token),
        ).fetchone()

    def describe(
        self,
        scan_id: str,
        token: str,
        *,
        creator: str,
        duration_ms: int,
        scan_end_ms: int,
        identity: ChannelIdentity | None = None,
        thumbnail: str | None = None,
        title: str | None = None,
    ) -> None:
        with self.db.connection() as connection:
            lock_profiles(connection)
            scan = self._owned(connection, scan_id, token)
            if scan is None:
                raise ScanLeaseLost("Scan lease is no longer active")
            profile_id = (
                scan["profile_id"]
                if scan["profile_assigned"]
                else ensure_profile(
                    connection,
                    name=(identity.name if identity else None) or creator,
                    identity=identity,
                )
            )
            connection.execute(
                "UPDATE recording_scans SET creator=%s,duration_ms=%s,scan_end_ms=%s,"
                # The recording's own still replaces a still a card took from its page earlier.
                "profile_id=%s,thumbnail_url=COALESCE(%s,thumbnail_url),"
                # An unnamed recording takes the stream's own title; a name the owner typed stays.
                "name_origin=CASE WHEN name IS NULL AND %s::text IS NOT NULL THEN 'stream' ELSE name_origin END,"
                "name=COALESCE(name,%s),updated_at=now() WHERE id=%s",
                (creator, duration_ms, scan_end_ms, profile_id, thumbnail, title, title, scan_id),
            )

    def renew(self, scan_id: str, token: str, lease_seconds: int) -> None:
        with self.db.connection() as connection:
            if self._owned(connection, scan_id, token) is None:
                raise ScanLeaseLost("Scan lease is no longer active")
            connection.execute(
                "UPDATE recording_scans SET lease_until=clock_timestamp()+"
                "(%s*interval '1 second') WHERE id=%s",
                (lease_seconds, scan_id),
            )

    def open_window(self, scan: Row) -> CandidateWindow | None:
        if scan["open_candidate_id"] is None:
            return None
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT * FROM scan_candidates WHERE id=%s AND scan_id=%s AND state='available'",
                (scan["open_candidate_id"], scan["id"]),
            ).fetchone()
        if row is None:
            return None
        return CandidateWindow(
            row["start_ms"],
            row["end_ms"],
            row["anchor_ms"],
            row["strength"],
            int(row["evidence"]["signals"]),
            row["id"],
        )

    def record_chunk(
        self, scan_id: str, token: str, lease_seconds: int, outcome: ChunkOutcome
    ) -> CandidateWindow | None:
        # Coverage, candidates and detector state commit together, so a restart resumes
        # exactly after the last recorded chunk.
        with self.db.connection() as connection:
            scan = self._owned(connection, scan_id, token)
            if scan is None:
                raise ScanLeaseLost("Scan lease is no longer active")
            coverage = scan["coverage"]
            if outcome.covered is not None:
                coverage = _with_interval(coverage, *outcome.covered)
            gaps = scan["gaps"]
            if outcome.gap is not None:
                start_ms, end_ms, reason = outcome.gap
                gaps = [*gaps, {"start_ms": start_ms, "end_ms": end_ms, "reason": reason}]
            failures = 0 if outcome.covered is not None else scan["consecutive_failures"] + 1

            if outcome.levels is not None:
                start_ms, levels = outcome.levels
                connection.execute(
                    "INSERT INTO scan_audio_levels(scan_id,start_ms,levels) VALUES(%s,%s,%s) "
                    "ON CONFLICT(scan_id,start_ms) DO UPDATE SET levels=EXCLUDED.levels",
                    (scan_id, start_ms, levels),
                )
            for window in outcome.touched:
                self._persist_window(connection, scan, window)
            suppressed = self._enforce_cap(connection, scan)
            open_window = outcome.open_window
            # A picked or evicted candidate is frozen; later signals start a new window.
            if open_window is not None and (
                open_window.id in suppressed
                or connection.execute(
                    "SELECT 1 FROM scan_candidates WHERE id=%s AND state='available'",
                    (open_window.id,),
                ).fetchone()
                is None
            ):
                open_window = None

            connection.execute(
                "UPDATE recording_scans SET coverage=%s,gaps=%s,scanned_through_ms=%s,"
                "scan_elapsed_ms=%s,detector_state=%s,open_candidate_id=%s,candidate_floor_ms=%s,"
                "consecutive_failures=%s,suppressed_candidates=suppressed_candidates+%s,"
                "lease_until=clock_timestamp()+(%s*interval '1 second'),updated_at=now() "
                "WHERE id=%s",
                (
                    Jsonb(coverage),
                    Jsonb(gaps),
                    outcome.scanned_through_ms,
                    outcome.elapsed_ms,
                    Jsonb(outcome.detector_state),
                    open_window.id if open_window is not None else None,
                    outcome.candidate_floor_ms,
                    failures,
                    len(suppressed),
                    lease_seconds,
                    scan_id,
                ),
            )
            return open_window

    def _persist_window(
        self, connection: Connection[Row], scan: Row, window: CandidateWindow
    ) -> None:
        values = (
            window.start_ms,
            window.end_ms,
            window.anchor_ms,
            window.strength,
            Jsonb(window.evidence()),
            preview_url(scan["url"], window.start_ms),
        )
        if window.id is not None:
            connection.execute(
                "UPDATE scan_candidates SET start_ms=%s,end_ms=%s,anchor_ms=%s,strength=%s,"
                "evidence=%s,preview_url=%s,updated_at=now() WHERE id=%s AND state='available'",
                (*values, window.id),
            )
            return
        # A rescan keeps picked candidates, so a new window stays clear of each of them.
        row = connection.execute(
            "INSERT INTO scan_candidates(scan_id,start_ms,end_ms,anchor_ms,strength,evidence,"
            "preview_url) SELECT %s,%s,%s,%s,%s,%s,%s WHERE NOT EXISTS (SELECT 1 FROM "
            "scan_candidates WHERE scan_id=%s AND state=ANY(%s) AND start_ms<%s AND end_ms>%s) "
            "RETURNING id",
            (
                scan["id"],
                *values,
                scan["id"],
                list(KEPT_PICK_STATES),
                window.end_ms + KEPT_MOMENT_CLEARANCE_MS,
                window.start_ms - KEPT_MOMENT_CLEARANCE_MS,
            ),
        ).fetchone()
        if row is not None:
            window.id = int(row["id"])

    def _enforce_cap(self, connection: Connection[Row], scan: Row) -> set[int]:
        # Keep the strongest candidates; picked candidates are never evicted.
        # The outer state check is re-evaluated against rows picked concurrently.
        rows = connection.execute(
            "DELETE FROM scan_candidates WHERE state='available' AND id IN (SELECT id "
            "FROM scan_candidates WHERE scan_id=%s AND state='available' "
            "ORDER BY strength DESC,id OFFSET GREATEST(0,%s-(SELECT count(*) "
            "FROM scan_candidates WHERE scan_id=%s AND state=ANY(%s)))) RETURNING id",
            (scan["id"], scan["max_candidates"], scan["id"], list(KEPT_PICK_STATES)),
        ).fetchall()
        return {int(row["id"]) for row in rows}

    def record_replay_progress(self, scan_id: str, token: str, offset_ms: int) -> None:
        """How far into the recording the chat replay download has reached, for the ranking progress bar. Fenced
        on the lease, so a cancelled or taken-over scan stops reporting."""
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE recording_scans SET chat_replay_through_ms=%s,updated_at=now() "
                "WHERE id=%s AND lease_token=%s AND state='scanning'",
                (offset_ms, scan_id, token),
            )

    def apply_fusion(self, scan_id: str, token: str, build: FusionBuilder) -> bool:
        """Replaces the scan's unpicked candidates with the fused pool. Candidate rows are locked first, so a pick
        made meanwhile either lands before (and is kept) or waits and finds its candidate replaced. Returns False
        when the builder declines, leaving the audio candidates in place."""
        with self.db.connection() as connection:
            scan = self._owned(connection, scan_id, token)
            if scan is None:
                raise ScanLeaseLost("Scan lease is no longer active")
            candidates = connection.execute(
                "SELECT id,start_ms,end_ms,state FROM scan_candidates WHERE scan_id=%s "
                "ORDER BY id FOR UPDATE",
                (scan_id,),
            ).fetchall()
            levels = connection.execute(
                "SELECT start_ms,levels FROM scan_audio_levels WHERE scan_id=%s ORDER BY start_ms",
                (scan_id,),
            ).fetchall()
            kept = {
                (row["start_ms"], row["end_ms"]): row["id"]
                for row in candidates
                if row["state"] in KEPT_PICK_STATES
            }
            fusion = build(scan, levels, list(kept))
            if fusion is None:
                return False
            connection.execute(
                "DELETE FROM scan_candidates WHERE scan_id=%s AND state='available'", (scan_id,)
            )
            for window in fusion.windows:
                connection.execute(
                    "INSERT INTO scan_candidates(scan_id,start_ms,end_ms,anchor_ms,strength,"
                    "evidence,preview_url,score,signals) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        scan_id,
                        window.start_ms,
                        window.end_ms,
                        window.anchor_ms,
                        window.strength,
                        Jsonb(window.evidence),
                        preview_url(scan["url"], window.start_ms),
                        window.score,
                        Jsonb(window.signals),
                    ),
                )
            # Picked candidates keep their window and evidence; they gain the fused breakdown.
            for bounds, window in fusion.kept.items():
                connection.execute(
                    "UPDATE scan_candidates SET score=%s,signals=%s,updated_at=now() WHERE id=%s",
                    (window.score, Jsonb(window.signals), kept[bounds]),
                )
            connection.execute(
                "UPDATE recording_scans SET signals=%s,signal_lanes=%s,open_candidate_id=NULL,"
                "updated_at=now() WHERE id=%s",
                (Jsonb(fusion.signals), Jsonb(fusion.lanes), scan_id),
            )
            return True

    def rescan(
        self,
        scan_id: str,
        mode: str,
        max_candidates: int,
        detector: Row,
        *,
        model: str | None = None,
    ) -> Row:
        """Queues a finished, partial, failed or cancelled scan again. Resuming keeps the scanned audio and its
        per-second levels, so the scanner finishes any unscanned part and ranks again; starting over clears them.
        Picks with a clip or still in production are kept; picks that produced nothing usable (skipped,
        failed, cancelled, or whose job or clip was deleted) are retired so their windows can be found again.
        Retired rows keep the link to their runs."""
        with self.db.connection() as connection:
            scan = connection.execute(
                "SELECT * FROM recording_scans WHERE id=%s AND deleted_at IS NULL FOR UPDATE",
                (scan_id,),
            ).fetchone()
            if scan is None:
                raise LookupError("Scan not found")
            if scan["state"] in ACTIVE_SCAN_STATES:
                raise ValueError("Scan is already running")
            stored = connection.execute(
                "SELECT count(*) AS chunks,coalesce(sum(cardinality(levels)),0) AS seconds "
                "FROM scan_audio_levels WHERE scan_id=%s",
                (scan_id,),
            ).fetchone()
            assert stored is not None
            covered = sum(
                math.ceil((end - start) / MILLISECONDS_PER_SECOND)
                for start, end in scan["coverage"]
            )
            # One missing second per chunk is the encoder shortfall the scanner tolerates.
            levels_cover = covered > 0 and (
                stored["seconds"] + stored["chunks"] + len(scan["coverage"]) >= covered
            )
            resume = mode == "auto" and levels_cover
            retired = connection.execute(
                "UPDATE scan_candidates c SET state='retired',updated_at=now() FROM runs r "
                "WHERE c.scan_id=%s AND c.state='queued' AND r.id=c.run_id AND ("
                "r.deleted_at IS NOT NULL OR r.clip_deleted_at IS NOT NULL "
                "OR r.state IN ('failed','cancelled','expired') "
                "OR (r.state='succeeded' AND r.current_revision_id IS NULL)) RETURNING c.id",
                (scan_id,),
            ).fetchall()
            if not resume:
                connection.execute("DELETE FROM scan_audio_levels WHERE scan_id=%s", (scan_id,))
                connection.execute(
                    "DELETE FROM scan_candidates WHERE scan_id=%s AND state='available'", (scan_id,)
                )
                connection.execute(
                    "UPDATE recording_scans SET coverage='[]',gaps='[]',scanned_through_ms=0,"
                    "detector_state='{}',candidate_floor_ms=0,suppressed_candidates=0 WHERE id=%s",
                    (scan_id,),
                )
            scan = connection.execute(
                "UPDATE recording_scans SET state='queued',reason=NULL,signals=NULL,signal_lanes=NULL,"
                "chat_replay_through_ms=NULL,"
                "open_candidate_id=NULL,consecutive_failures=0,scan_elapsed_ms=0,worker_id=NULL,"
                "lease_token=NULL,lease_until=NULL,finished_at=NULL,max_candidates=%s,detector=%s,"
                "initial_model=COALESCE(initial_model,model),model=COALESCE(%s,model),"
                "updated_at=now() WHERE id=%s RETURNING *",
                (max_candidates, Jsonb(detector), model, scan_id),
            ).fetchone()
            assert scan is not None
            record_event(
                connection,
                None,
                "scan_restarted",
                {
                    **_scan_event(scan),
                    "mode": "resume" if resume else "full",
                    "retired_picks": len(retired),
                },
            )
            return scan

    def finish(self, scan_id: str, token: str, state: str, reason: str | None = None) -> bool:
        with self.db.connection() as connection:
            scan = connection.execute(
                "UPDATE recording_scans SET state=%s,reason=%s,lease_token=NULL,"
                "lease_until=NULL,open_candidate_id=NULL,finished_at=now(),updated_at=now() "
                "WHERE id=%s AND lease_token=%s AND state='scanning' RETURNING *",
                (state, reason, scan_id, token),
            ).fetchone()
            if scan is not None:
                count = connection.execute(
                    "SELECT count(*) AS count FROM scan_candidates WHERE scan_id=%s "
                    "AND state<>'retired'",
                    (scan_id,),
                ).fetchone()
                assert count is not None
                record_event(
                    connection,
                    None,
                    "scan_finished",
                    {
                        **_scan_event(scan),
                        "state": state,
                        "reason": reason,
                        "moments": count["count"],
                    },
                )
            return scan is not None

    def cancel(self, scan_id: str) -> Row:
        with self.db.connection() as connection:
            scan = connection.execute(
                "UPDATE recording_scans SET state='cancelled',reason='owner_cancelled',"
                "lease_token=NULL,lease_until=NULL,open_candidate_id=NULL,finished_at=now(),"
                "updated_at=now() WHERE id=%s AND deleted_at IS NULL "
                "AND state IN ('queued','scanning') RETURNING *",
                (scan_id,),
            ).fetchone()
            if scan is None:
                scan = connection.execute(
                    "SELECT * FROM recording_scans WHERE id=%s AND deleted_at IS NULL", (scan_id,)
                ).fetchone()
        if scan is None:
            raise LookupError("Scan not found")
        return scan

    def poster(self, scan_id: str) -> tuple[str, str | None] | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT url, thumbnail_url FROM recording_scans WHERE id=%s AND deleted_at IS NULL",
                (scan_id,),
            ).fetchone()
        if row is None:
            return None
        return row["url"], row["thumbnail_url"]

    def remember_thumbnail(
        self, scan_id: str, thumbnail: str, replacing: str | None = None
    ) -> None:
        """Store a found still unless another arrived meanwhile; `replacing` is an unusable value it may overwrite."""
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE recording_scans SET thumbnail_url=%s WHERE id=%s AND deleted_at IS NULL "
                "AND (thumbnail_url IS NULL OR thumbnail_url='' OR thumbnail_url=%s)",
                (thumbnail, scan_id, replacing),
            )

    def get(self, scan_id: str) -> Row | None:
        with self.db.connection() as connection:
            scan = connection.execute(
                "SELECT * FROM recording_scans WHERE id=%s AND deleted_at IS NULL", (scan_id,)
            ).fetchone()
            if scan is not None:
                scan["candidates"] = connection.execute(
                    "SELECT * FROM scan_candidates WHERE scan_id=%s AND state<>'retired' "
                    "ORDER BY start_ms,id",
                    (scan_id,),
                ).fetchall()
                # The newest clip's source video is the footage the owner draws the webcam box on.
                preview = connection.execute(
                    "SELECT r.source_metadata->>'media_artifact_id' AS media FROM scan_candidates c "
                    "JOIN runs r ON r.id=c.run_id WHERE c.scan_id=%s AND r.deleted_at IS NULL "
                    "AND r.source_metadata ? 'media_artifact_id' ORDER BY r.created_at DESC LIMIT 1",
                    (scan_id,),
                ).fetchone()
                scan["webcam_preview_artifact_id"] = preview["media"] if preview else None
        return scan

    def list_scans(
        self,
        limit: int = DEFAULT_PAGE_SIZE,
        before: str | None = None,
        profile_id: str | None = None,
        before_id: str | None = None,
    ) -> list[Row]:
        query, params = scan_list_query(limit, before, profile_id, before_id)
        with self.db.connection() as connection:
            return connection.execute(query, params).fetchall()

    def list_recording_library(self, filters: RecordingLibraryFilters) -> list[Row]:
        query, params = recording_library_query(filters)
        with self.db.connection() as connection:
            return connection.execute(query, params).fetchall()

    def rename(self, scan_id: str, name: str | None) -> Row:
        with self.db.connection() as connection:
            scan = connection.execute(
                "UPDATE recording_scans SET name=%s,name_origin=%s,updated_at=now() "
                "WHERE id=%s AND deleted_at IS NULL RETURNING *",
                (name, "owner" if name is not None else None, scan_id),
            ).fetchone()
        if scan is None:
            raise LookupError("Scan not found")
        return scan

    def name_by_editor(self, scan_id: str, name: str) -> bool:
        """The AI editor's name, unless the owner has named the recording since."""
        with self.db.connection() as connection:
            row = connection.execute(
                "UPDATE recording_scans SET name=%s,name_origin='editor',updated_at=now() "
                "WHERE id=%s AND deleted_at IS NULL AND (name_origin IS NULL OR name_origin='stream') "
                "RETURNING id",
                (name, scan_id),
            ).fetchone()
        return row is not None

    def set_webcam_box(self, scan_id: str, box: NormalizedRectangle | None) -> Row:
        with self.db.connection() as connection:
            scan = connection.execute(
                "UPDATE recording_scans SET webcam_box=%s,webcam_box_origin=%s,updated_at=now() "
                "WHERE id=%s AND deleted_at IS NULL RETURNING *",
                (
                    Jsonb(box.model_dump()) if box is not None else None,
                    "owner" if box is not None else None,
                    scan_id,
                ),
            ).fetchone()
        if scan is None:
            raise LookupError("Scan not found")
        return scan

    def set_clip_layout(self, scan_id: str, layout: ClipLayoutPreference | None) -> Row:
        with self.db.connection() as connection:
            ensure_layout_preference(connection, layout)
            scan = connection.execute(
                "UPDATE recording_scans SET clip_layout=%s,updated_at=now() "
                "WHERE id=%s AND deleted_at IS NULL RETURNING id,clip_layout",
                (layout, scan_id),
            ).fetchone()
        if scan is None:
            raise LookupError("Scan not found")
        return scan

    def request_picks(self, scan_id: str, candidate_ids: list[int]) -> list[Row]:
        with self.db.connection() as connection:
            self.ensure_pickable(connection, scan_id)
            connection.execute(
                "UPDATE scan_candidates c SET state='requested',reason=NULL,picked_at=now(),"
                "picked_model=s.model,updated_at=now() FROM recording_scans s "
                "WHERE c.scan_id=s.id AND c.scan_id=%s AND c.id=ANY(%s) AND c.state='available'",
                (scan_id, candidate_ids),
            )
            return connection.execute(
                "SELECT c.*,s.url,s.source_quality,COALESCE(c.picked_model,s.model) AS model,"
                "r.deleted_at AS run_deleted_at "
                "FROM scan_candidates c JOIN recording_scans s ON s.id=c.scan_id "
                "LEFT JOIN runs r ON r.id=c.run_id "
                "WHERE c.scan_id=%s AND c.id=ANY(%s) ORDER BY c.id",
                (scan_id, candidate_ids),
            ).fetchall()

    @staticmethod
    def ensure_pickable(connection: Connection[Row], scan_id: str) -> None:
        scan = connection.execute(
            "SELECT 1 FROM recording_scans WHERE id=%s AND deleted_at IS NULL FOR NO KEY UPDATE",
            (scan_id,),
        ).fetchone()
        if scan is None:
            raise LookupError("Scan not found")

    def ensure_current_pick(self, connection: Connection[Row], candidate: Row) -> None:
        self.ensure_pickable(connection, candidate["scan_id"])
        pick = connection.execute(
            "SELECT 1 FROM scan_candidates WHERE id=%s AND state IN ('requested','queued') "
            "AND picked_at IS NOT DISTINCT FROM %s FOR UPDATE",
            (candidate["id"], candidate["picked_at"]),
        ).fetchone()
        if pick is None:
            raise ValueError("Moment pick changed before admission")

    def waiting_picks(self, limit: int) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT c.*,s.url,s.source_quality,COALESCE(c.picked_model,s.model) AS model "
                "FROM scan_candidates c JOIN recording_scans s "
                "ON s.id=c.scan_id WHERE s.deleted_at IS NULL AND c.state='requested' "
                "ORDER BY c.picked_at,c.id LIMIT %s",
                (limit,),
            ).fetchall()

    def mark_queued(self, candidate_id: int, run_id: str) -> None:
        # Accepting 'available' keeps the run tied if a concurrent admission released the pick;
        # the deterministic idempotency key yields the same run either way.
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE scan_candidates SET state='queued',run_id=%s,reason=NULL,"
                "queued_at=COALESCE(queued_at,now()),updated_at=now() "
                "WHERE id=%s AND state IN ('available','requested','queued')",
                (run_id, candidate_id),
            )

    def mark_waiting(self, candidate_id: int, picked_at: datetime | None, reason: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE scan_candidates SET reason=%s,updated_at=now() "
                "WHERE id=%s AND state='requested' AND picked_at IS NOT DISTINCT FROM %s",
                (reason, candidate_id, picked_at),
            )

    def release_pick(self, candidate_id: int, picked_at: datetime | None, reason: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE scan_candidates SET state='available',reason=%s,picked_model=NULL,updated_at=now() "
                "WHERE id=%s AND state='requested' AND picked_at IS NOT DISTINCT FROM %s",
                (reason, candidate_id, picked_at),
            )

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any

from psycopg import Connection

from clip_factory.features.jobs import lock_admission, record_event
from clip_factory.infrastructure.database import Database

from .artifacts import FilesystemArtifactStore

Row = dict[str, Any]
TERMINAL_RUN_STATES = frozenset({"succeeded", "failed", "cancelled", "expired"})
ACTIVE_SCAN_STATES = frozenset({"queued", "scanning"})

# Submission commands also cover a pick that queued a run just before its candidate link committed.
SCAN_RUN_LINKS = """
    SELECT c.scan_id, COALESCE(c.run_id, cmd.run_id) AS run_id, cmd.idempotency_key
    FROM scan_candidates c LEFT JOIN submission_commands cmd
    ON cmd.idempotency_key='scan:' || c.scan_id || ':' || c.id::text
"""


@dataclass(frozen=True)
class Reclamation:
    reclaimed_bytes: int = 0
    reclaimed_artifacts: int = 0
    deferred_artifacts: int = 0


@dataclass
class Deletion:
    artifact_ids: list[str] = field(default_factory=list)
    reclamation: Reclamation = field(default_factory=Reclamation)


def stage_writes_in_flight(connection: Connection[Row]) -> bool:
    return (
        connection.execute("SELECT 1 FROM jobs WHERE status='running' LIMIT 1").fetchone()
        is not None
    )


def reclaim_artifacts(store: FilesystemArtifactStore, artifact_ids: list[str]) -> Reclamation:
    reclaimed_bytes = reclaimed_artifacts = deferred = 0
    try:
        for artifact_id in artifact_ids:
            try:
                path = store.path_for(artifact_id)
                size = path.stat().st_size
                path.unlink()
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                deferred += 1
                continue
            reclaimed_bytes += size
            reclaimed_artifacts += 1
    finally:
        store.invalidate_usage()
    return Reclamation(reclaimed_bytes, reclaimed_artifacts, deferred)


def _check_terminal(connection: Connection[Row], run: Row) -> None:
    if (
        run["state"] not in TERMINAL_RUN_STATES
        or connection.execute(
            "SELECT 1 FROM jobs j LEFT JOIN invocations i ON i.job_id=j.id "
            "WHERE j.run_id=%s AND (j.status IN ('queued','running') "
            "OR i.state IN ('reserved','ambiguous')) LIMIT 1",
            (run["id"],),
        ).fetchone()
    ):
        raise ValueError("Cancel active work and resolve pending invocations before removal")


def _detach_artifacts(
    connection: Connection[Row], run_ids: list[str], *, clip_only: bool
) -> list[str]:
    if not run_ids:
        return []
    # Publication and reference removal must see a consistent set of registered references.
    connection.execute("LOCK TABLE artifacts,artifact_references IN SHARE ROW EXCLUSIVE MODE")
    scope = " AND purpose IN ('render','assess')" if clip_only else ""
    detached = connection.execute(
        "DELETE FROM artifact_references WHERE run_id=ANY(%s)" + scope + " RETURNING artifact_id",
        (run_ids,),
    ).fetchall()
    rows = connection.execute(
        "UPDATE artifacts a SET deleted_at=now() WHERE a.id=ANY(%s) "
        "AND NOT EXISTS(SELECT 1 FROM artifact_references r WHERE r.artifact_id=a.id) "
        "RETURNING a.id",
        ([row["artifact_id"] for row in detached],),
    ).fetchall()
    return [row["id"] for row in rows]


class OwnerDeletion:
    def __init__(self, db: Database, store: FilesystemArtifactStore) -> None:
        self.db = db
        self.store = store

    @contextmanager
    def _deleting(self) -> Iterator[tuple[Connection[Row], Deletion]]:
        # Keep admission and the storage lock through removal. A new writer can claim work
        # after commit, but cannot start publishing bytes until we release the storage lock.
        with self.store.lock():
            with self.db.connection() as connection:
                lock_admission(connection)
                deletion = Deletion()
                yield connection, deletion
                in_flight = bool(deletion.artifact_ids) and stage_writes_in_flight(connection)
            if deletion.artifact_ids:
                deletion.reclamation = (
                    Reclamation(deferred_artifacts=len(deletion.artifact_ids))
                    if in_flight
                    else reclaim_artifacts(self.store, deletion.artifact_ids)
                )

    def delete_clip(self, run_id: str) -> Row:
        return self._delete_run(run_id, clip_only=True)

    def delete_run(self, run_id: str) -> Row:
        return self._delete_run(run_id, clip_only=False)

    def _delete_run(self, run_id: str, *, clip_only: bool) -> Row:
        with self._deleting() as (connection, deletion):
            run = connection.execute(
                "SELECT * FROM runs WHERE id=%s FOR UPDATE", (run_id,)
            ).fetchone()
            if run is None or (clip_only and run["current_revision_id"] is None):
                raise LookupError("Resource not found")
            timestamp = "clip_deleted_at" if clip_only else "deleted_at"
            if run[timestamp] is None:
                _check_terminal(connection, run)
                if clip_only:
                    connection.execute(
                        "UPDATE runs SET clip_deleted_at=now(),approved_revision_id=NULL,updated_at=now() "
                        "WHERE id=%s",
                        (run_id,),
                    )
                else:
                    self._mark_runs_removed(connection, [run_id])
                deletion.artifact_ids = _detach_artifacts(connection, [run_id], clip_only=clip_only)
                record_event(connection, run_id, "clip_deleted" if clip_only else "run_deleted")
        return {"run_id": run_id, "deleted": True, **asdict(deletion.reclamation)}

    def delete_recording(self, scan_id: str) -> Row:
        removed: list[str] = []
        with self._deleting() as (connection, deletion):
            scan = connection.execute(
                "SELECT state,deleted_at FROM recording_scans WHERE id=%s FOR UPDATE", (scan_id,)
            ).fetchone()
            if scan is None:
                raise LookupError("Recording not found")
            if scan["deleted_at"] is None:
                if scan["state"] in ACTIVE_SCAN_STATES:
                    raise ValueError("Cancel the recording scan before removal")
                runs = self._exclusive_runs(connection, scan_id)
                for run in runs:
                    _check_terminal(connection, run)
                removed = [run["id"] for run in runs]
                self._mark_runs_removed(connection, removed)
                connection.execute(
                    "UPDATE recording_scans SET deleted_at=now(),updated_at=now() WHERE id=%s",
                    (scan_id,),
                )
                deletion.artifact_ids = _detach_artifacts(connection, removed, clip_only=False)
                record_event(
                    connection, None, "recording_deleted", {"scan_id": scan_id, "run_ids": removed}
                )
        return {
            "scan_id": scan_id,
            "deleted": True,
            "run_ids": removed,
            **asdict(deletion.reclamation),
        }

    @staticmethod
    def _mark_runs_removed(connection: Connection[Row], run_ids: list[str]) -> None:
        connection.execute(
            "UPDATE runs SET deleted_at=now(),clip_deleted_at=COALESCE(clip_deleted_at,now()),"
            "approved_revision_id=NULL,updated_at=now() WHERE id=ANY(%s)",
            (run_ids,),
        )

    @staticmethod
    def _exclusive_runs(connection: Connection[Row], scan_id: str) -> list[Row]:
        return connection.execute(
            "WITH links AS (" + SCAN_RUN_LINKS + ") "
            "SELECT r.* FROM runs r WHERE r.deleted_at IS NULL "
            "AND EXISTS(SELECT 1 FROM links l WHERE l.scan_id=%s AND l.run_id=r.id) "
            "AND NOT EXISTS(SELECT 1 FROM links l JOIN recording_scans s ON s.id=l.scan_id "
            "WHERE l.scan_id<>%s AND l.run_id=r.id AND s.deleted_at IS NULL) "
            "AND NOT EXISTS(SELECT 1 FROM submission_commands c WHERE c.run_id=r.id "
            "AND NOT EXISTS(SELECT 1 FROM links l WHERE l.idempotency_key=c.idempotency_key)) "
            "ORDER BY r.id FOR UPDATE OF r",
            (scan_id, scan_id),
        ).fetchall()

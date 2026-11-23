from clip_factory.infrastructure.database import Database

from .records import ARTIFACT_PATTERN, Row


def get_run(db: Database, run_id: str) -> Row | None:
    with db.connection() as connection:
        run = connection.execute(
            "SELECT * FROM runs WHERE id=%s AND deleted_at IS NULL", (run_id,)
        ).fetchone()
        if run:
            run["jobs"] = connection.execute(
                "SELECT id,stage,revision,status,attempts,available_at,lease_until,error,created_at FROM jobs WHERE run_id=%s ORDER BY id",
                (run_id,),
            ).fetchall()
            run["invocations"] = connection.execute(
                "SELECT i.id,i.job_id,i.state,i.workspace,i.created_at,i.finished_at "
                "FROM invocations i JOIN jobs j ON j.id=i.job_id WHERE j.run_id=%s ORDER BY i.id",
                (run_id,),
            ).fetchall()
        return run


def run_summaries(db: Database, run_ids: list[str]) -> list[Row]:
    with db.connection() as connection:
        return connection.execute(
            "SELECT id,state,disposition,revision,current_revision_id,approved_revision_id,"
            "clip_deleted_at,created_at,updated_at FROM runs "
            "WHERE id=ANY(%s) AND deleted_at IS NULL ORDER BY created_at,id",
            (run_ids,),
        ).fetchall()


def list_runs(
    db: Database,
    limit: int = 50,
    before: str | None = None,
    profile_id: str | None = None,
) -> list[Row]:
    with db.connection() as connection:
        return connection.execute(
            "SELECT * FROM runs WHERE deleted_at IS NULL "
            "AND (%s::timestamptz IS NULL OR created_at<%s::timestamptz) "
            "AND (%s::text IS NULL OR profile_id=%s) "
            "ORDER BY created_at DESC,id DESC LIMIT %s",
            (before, before, profile_id, profile_id, max(1, min(limit, 100))),
        ).fetchall()


def events(db: Database, limit: int = 50, before: int | None = None) -> list[Row]:
    with db.connection() as connection:
        return connection.execute(
            "SELECT * FROM events WHERE (%s::bigint IS NULL OR id<%s) ORDER BY id DESC LIMIT %s",
            (before, before, max(1, min(limit, 100))),
        ).fetchall()


def get_artifact(db: Database, artifact_id: str) -> Row | None:
    if not ARTIFACT_PATTERN.fullmatch(artifact_id):
        return None
    with db.connection() as connection:
        return connection.execute(
            "SELECT * FROM artifacts WHERE id=%s AND deleted_at IS NULL", (artifact_id,)
        ).fetchone()


def list_artifacts(db: Database, run_id: str | None = None) -> list[Row]:
    with db.connection() as connection:
        return connection.execute(
            "SELECT DISTINCT a.* FROM artifacts a JOIN artifact_references r ON r.artifact_id=a.id WHERE (%s::text IS NULL OR r.run_id=%s) ORDER BY a.created_at,a.id",
            (run_id, run_id),
        ).fetchall()

from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database
from clip_factory.limits import NO_EDITOR_MODEL

from .records import Row, lock_admission, record_event

# Runs still waiting for their first editorial decision. Running work keeps its editor, and a run whose editor
# already answered (or may have) keeps that editor so one clip is never judged by two editors.
MOVABLE_RUN_STATES = ("queued", "waiting_quota", "auth_required", "blocked")
WAITING_JOB_STATES = ("queued", "waiting_quota", "auth_required", "blocked")


def move_waiting_runs(
    db: Database, from_provider: str, to_provider: str, runtime: str, model: str
) -> Row:
    """Move runs waiting on one editor to another, recording the new editor in each run's snapshot."""
    if from_provider == to_provider:
        raise ValueError("Choose a different editor to move waiting clip jobs to")
    with db.connection() as connection:
        lock_admission(connection)
        runs = connection.execute(
            "SELECT r.id, r.snapshot FROM runs r WHERE r.editorial_provider=%s AND r.deleted_at IS NULL "
            # Runs made without an editor wait on none, so they stay as they are.
            f"AND r.snapshot->>'model' IS DISTINCT FROM '{NO_EDITOR_MODEL}' "
            "AND r.state=ANY(%s::text[]) AND NOT EXISTS (SELECT 1 FROM invocations i JOIN jobs j ON j.id=i.job_id "
            "WHERE j.run_id=r.id AND i.state IN ('reserved','ambiguous','completed')) FOR UPDATE",
            (from_provider, list(MOVABLE_RUN_STATES)),
        ).fetchall()
        for run in runs:
            snapshot = {**run["snapshot"], "model": model, "editorial_runtime": runtime}
            connection.execute(
                "UPDATE runs SET snapshot=%s,editorial_provider=%s,state='queued',updated_at=now() WHERE id=%s",
                (Jsonb(snapshot), to_provider, run["id"]),
            )
            connection.execute(
                "UPDATE jobs SET status='queued',available_at=now() WHERE run_id=%s AND status=ANY(%s::text[])",
                (run["id"], list(WAITING_JOB_STATES)),
            )
        moved = [run["id"] for run in runs]
        if moved:
            record_event(
                connection,
                None,
                "runs_moved",
                {"from_provider": from_provider, "to_provider": to_provider, "count": len(moved)},
            )
        return {"moved": len(moved), "provider": to_provider}

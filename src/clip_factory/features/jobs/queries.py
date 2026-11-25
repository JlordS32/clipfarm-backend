from typing import Any

from clip_factory.infrastructure.database import Database

from .records import ARTIFACT_PATTERN, Row


def editorial_verdict(context: dict[str, Any] | None) -> dict[str, Any] | None:
    """The editor's latest verdict on a run, so the owner can see why a moment was kept, skipped or sent
    to review. The preview assessment supersedes the selection once it has run."""
    context = context or {}
    history = context.get("verdicts")
    if isinstance(history, list) and history:
        return dict(history[-1])
    assessment = context.get("assessment")
    decision = context.get("decision")
    concerns = decision.get("concerns", []) if isinstance(decision, dict) else []
    if isinstance(assessment, dict) and assessment.get("reason"):
        return {
            "stage": "assess",
            "outcome": assessment.get("outcome"),
            "reason": assessment["reason"],
            "concerns": concerns,
        }
    if isinstance(decision, dict) and decision.get("reason"):
        return {
            "stage": "select",
            "outcome": decision.get("disposition"),
            "reason": decision["reason"],
            "concerns": concerns,
        }
    return None


def verdict_history(context: dict[str, Any] | None, result: dict[str, Any]) -> list[dict[str, Any]]:
    """The run's verdicts after an editorial stage result: every earlier one plus the one this result records,
    so a retry or an owner edit does not hide why a moment was first kept or skipped."""
    context = context or {}
    earlier = context.get("verdicts")
    history = list(earlier) if isinstance(earlier, list) else []
    latest = editorial_verdict(
        {
            "assessment": result.get("assessment"),
            "decision": result.get("decision") or context.get("decision"),
        }
        if "assessment" in result
        else {"decision": result.get("decision")}
    )
    return [*history, latest] if latest is not None else history


def get_run(db: Database, run_id: str) -> Row | None:
    with db.connection() as connection:
        run = connection.execute(
            "SELECT * FROM runs WHERE id=%s AND deleted_at IS NULL", (run_id,)
        ).fetchone()
        if run:
            run["editorial"] = editorial_verdict(run["context"])
            run["editorial_history"] = run["context"].get("verdicts", [])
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
        runs = connection.execute(
            "SELECT id,state,disposition,revision,current_revision_id,approved_revision_id,"
            "clip_deleted_at,deleted_at,created_at,updated_at,"
            "jsonb_build_object('decision',context->'decision','assessment',context->'assessment') AS verdict "
            # Deleted runs stay listed so a picked moment can say its job was deleted.
            "FROM runs WHERE id=ANY(%s) ORDER BY created_at,id",
            (run_ids,),
        ).fetchall()
    for run in runs:
        run["editorial"] = editorial_verdict(run.pop("verdict"))
    return runs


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

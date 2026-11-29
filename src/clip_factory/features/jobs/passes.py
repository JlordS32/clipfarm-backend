from datetime import UTC, datetime
from typing import Literal, Self

from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from clip_factory.infrastructure.database import Database
from clip_factory.limits import EDITOR_CLIP_MAX_MS, NO_EDITOR_MODEL, SOURCE_WINDOW_MAX_MS

from .policy import QueuePolicy
from .records import Row, lock_admission, record_event
from .submission import ensure_submission_capacity

PASS_NOTE_LIMIT = 1000
PASS_PREDICATE = "state='succeeded' AND disposition='reject' AND current_revision_id IS NULL"
MAKE_CLIP = "make_clip"
ASK_AGAIN = "ask_again"
PASS_CONTEXT = "pass_recovery"


class PassRecovery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    action: Literal["make_clip", "ask_again"]
    pass_job_id: int = Field(gt=0)
    note: str | None = Field(default=None, max_length=PASS_NOTE_LIMIT)

    @model_validator(mode="after")
    def note_for_editor(self) -> Self:
        if self.note is not None and "\x00" in self.note:
            raise ValueError("The note must contain readable text")
        if self.action == ASK_AGAIN and not (self.note or "").strip():
            raise ValueError("Add a note for the editor")
        if self.action == MAKE_CLIP and self.note is not None:
            raise ValueError("A note is only used when asking the editor again")
        return self


def is_passed(run: Row) -> bool:
    return bool(
        run["state"] == "succeeded"
        and run["disposition"] == "reject"
        and run["current_revision_id"] is None
    )


def clip_duration_limit(context: Row) -> int:
    if context.get(PASS_CONTEXT, {}).get("action") == MAKE_CLIP:
        return SOURCE_WINDOW_MAX_MS
    return EDITOR_CLIP_MAX_MS


def passed_moment(connection: Connection[Row], run: Row) -> Row | None:
    if not is_passed(run):
        return None
    media = run["source_metadata"].get("media_artifact_id")
    required = {
        media,
        run["context"].get("packet_artifact_id"),
        run["context"].get("transcript_artifact_id"),
    }
    stored = {
        row["id"]
        for row in connection.execute(
            "SELECT a.id FROM artifacts a JOIN artifact_references r ON r.artifact_id=a.id "
            "WHERE r.run_id=%s AND a.deleted_at IS NULL AND a.id=ANY(%s)",
            (run["id"], sorted(required - {None})),
        ).fetchall()
    }
    job = connection.execute(
        "SELECT id FROM jobs WHERE run_id=%s ORDER BY id DESC LIMIT 1",
        (run["id"],),
    ).fetchone()
    return {
        "source_artifact_id": media if media in stored else None,
        "pass_job_id": job["id"] if job is not None and required <= stored else None,
    }


def recover_pass(db: Database, policy: QueuePolicy, run_id: str, command: PassRecovery) -> Row:
    note = command.note.strip() if command.note is not None else None
    request = {"action": command.action, "pass_job_id": command.pass_job_id, "note": note}
    with db.connection() as connection:
        lock_admission(connection)
        run = connection.execute(
            "SELECT * FROM runs WHERE id=%s AND deleted_at IS NULL FOR UPDATE", (run_id,)
        ).fetchone()
        if run is None:
            raise LookupError("Run not found")
        previous = run["context"].get(PASS_CONTEXT)
        if previous and all(previous.get(key) == value for key, value in request.items()):
            return run
        moment = passed_moment(connection, run)
        if moment is None or moment["pass_job_id"] != command.pass_job_id:
            raise ValueError("This pass has changed or its recorded moment is unavailable")
        if command.action == ASK_AGAIN:
            used = connection.execute(
                "SELECT count(*) AS count FROM invocations WHERE source_id=%s", (run["source_id"],)
            ).fetchone()
            if run["snapshot"]["model"] == NO_EDITOR_MODEL or (
                used is not None and used["count"] >= policy.max_invocations_per_source
            ):
                raise ValueError("No editor call is available for this moment")
        ensure_submission_capacity(connection, policy, run["stream_key"])
        revision = run["revision"] + 1
        stage = "render" if command.action == MAKE_CLIP else "select"
        connection.execute(
            "INSERT INTO jobs(run_id,stage,revision) VALUES(%s,%s,%s)",
            (run_id, stage, revision),
        )
        recovery = {**request, "requested_at": datetime.now(UTC).isoformat()}
        updated = connection.execute(
            "UPDATE runs SET context=context || %s,state='queued',disposition=NULL,"
            "revision=%s,updated_at=now() WHERE id=%s RETURNING *",
            (Jsonb({PASS_CONTEXT: recovery}), revision, run_id),
        ).fetchone()
        assert updated is not None
        record_event(connection, run_id, "pass_recovery_queued", {"action": command.action})
        return updated

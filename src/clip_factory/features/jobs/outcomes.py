from psycopg.types.json import Jsonb

from clip_factory.features.streamers import bind_run_profile, lock_profiles
from clip_factory.infrastructure.database import Database

from .leases import owned
from .passes import PASS_CONTEXT
from .policy import STAGES, WAIT_STATES, QueuePolicy
from .records import Row, lock_admission, record_event
from .submission import register_artifacts


def fail(
    db: Database,
    policy: QueuePolicy,
    job_id: int,
    token: str,
    state: str,
    error: Row,
    retry_seconds: int | None = None,
) -> bool:
    allowed = WAIT_STATES | {"failed", "retry", "queued", "cancelled"}
    if state not in allowed:
        raise ValueError("Invalid failure state")
    delay = policy.retry_seconds if retry_seconds is None else retry_seconds
    if delay < 0:
        raise ValueError("Retry delay must be nonnegative")
    with db.connection() as connection:
        lock_admission(connection)
        job = owned(connection, job_id, token)
        if job is None:
            return False
        status = "queued" if state in {"retry", "queued"} else state
        if status == "queued" and job["attempts"] >= policy.max_attempts:
            status = "failed"
        ambiguous = error.get("ambiguous") is True
        if ambiguous:
            status = "blocked"
        if status in {"waiting_quota", "auth_required"}:
            connection.execute("UPDATE jobs SET attempts=attempts-1 WHERE id=%s", (job_id,))
        connection.execute(
            "UPDATE invocations SET state=%s,finished_at=CASE WHEN %s THEN NULL ELSE now() END WHERE job_id=%s AND lease_token=%s AND state='reserved'",
            ("ambiguous" if ambiguous else "failed", ambiguous, job_id, token),
        )
        connection.execute(
            "UPDATE jobs SET status=%s,error=%s,lease_token=NULL,lease_until=NULL,available_at=now()+(%s * interval '1 second') WHERE id=%s",
            (status, Jsonb(error), delay, job_id),
        )
        connection.execute(
            "UPDATE runs SET state=%s,updated_at=now() WHERE id=%s", (status, job["run_id"])
        )
        if status in {"waiting_quota", "auth_required"} or ambiguous:
            # A provider that names its reset time lets the owner see when waiting jobs can run again.
            reset_at = error.get("reset_at") if status == "waiting_quota" else None
            connection.execute(
                "UPDATE account_state SET state=%s,reason=%s,reset_at=%s,updated_at=now() WHERE provider=%s",
                (
                    status,
                    "ambiguous_invocation" if ambiguous else status,
                    reset_at,
                    job["editorial_provider"],
                ),
            )
        record_event(connection, job["run_id"], "failed", {"stage": job["stage"], "state": status})
        return True


def cancel(db: Database, run_id: str) -> Row:
    with db.connection() as connection:
        lock_admission(connection)

        # Jobs are locked before their run, matching lease outcomes that skip the admission lock.
        connection.execute("SELECT id FROM jobs WHERE run_id=%s ORDER BY id FOR UPDATE", (run_id,))
        run = connection.execute(
            "SELECT * FROM runs WHERE id=%s AND deleted_at IS NULL FOR UPDATE", (run_id,)
        ).fetchone()
        if run is None:
            raise LookupError("Run not found")
        if run["state"] in {"cancelled", "succeeded"}:
            return run
        ambiguous = connection.execute(
            "UPDATE invocations SET state='ambiguous' WHERE state='reserved' "
            "AND job_id IN (SELECT id FROM jobs WHERE run_id=%s) RETURNING provider",
            (run_id,),
        ).fetchone()
        if ambiguous:
            connection.execute(
                "UPDATE account_state SET state='blocked',reason='cancelled_invocation',updated_at=now() WHERE provider=%s",
                (ambiguous["provider"],),
            )
        connection.execute(
            "UPDATE jobs SET status='cancelled',lease_token=NULL,lease_until=NULL WHERE run_id=%s AND status<>'succeeded'",
            (run_id,),
        )
        original_pass = (
            run["context"].get(PASS_CONTEXT)
            and run["current_revision_id"] is None
            and not connection.execute(
                "SELECT 1 FROM invocations i JOIN jobs j ON j.id=i.job_id "
                "WHERE j.run_id=%s AND i.state IN ('reserved','ambiguous')",
                (run_id,),
            ).fetchone()
        )
        row = connection.execute(
            "UPDATE runs SET state=%s,disposition=%s,updated_at=now() WHERE id=%s RETURNING *",
            ("succeeded", "reject", run_id)
            if original_pass
            else ("cancelled", run["disposition"], run_id),
        ).fetchone()
        assert row is not None
        record_event(connection, run_id, "cancelled")
        return row


def retry(db: Database, policy: QueuePolicy, run_id: str) -> Row:
    with db.connection() as connection:
        lock_admission(connection)
        run = connection.execute(
            "SELECT * FROM runs WHERE id=%s AND deleted_at IS NULL FOR UPDATE", (run_id,)
        ).fetchone()
        if run is None:
            raise LookupError("Run not found")
        if run["clip_deleted_at"] is not None:
            raise ValueError("A removed clip cannot be retried")
        if run["state"] not in {"failed", "blocked", "waiting_quota", "auth_required"}:
            raise ValueError("Run is not retryable")
        if connection.execute(
            "SELECT 1 FROM invocations i JOIN jobs j ON j.id=i.job_id WHERE j.run_id=%s AND i.state IN ('reserved','ambiguous')",
            (run_id,),
        ).fetchone():
            raise ValueError("Reconcile ambiguous invocation before retry")
        job = connection.execute(
            "SELECT * FROM jobs WHERE run_id=%s AND status<>'succeeded' ORDER BY id DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        if job is None:
            raise ValueError("Run has no retryable stage")
        if job["attempts"] >= policy.max_attempts:
            raise ValueError("Stage attempt budget exhausted")
        connection.execute(
            "UPDATE jobs SET status='queued',available_at=now(),error=NULL WHERE id=%s",
            (job["id"],),
        )
        row = connection.execute(
            "UPDATE runs SET state='queued',updated_at=now() WHERE id=%s RETURNING *", (run_id,)
        ).fetchone()
        assert row is not None
        record_event(connection, run_id, "retried")
        return row


def complete(
    db: Database,
    job_id: int,
    token: str,
    result: Row,
    artifacts: list[Row],
    next_stage: str | None,
) -> bool:
    if next_stage is not None and next_stage not in STAGES:
        raise ValueError("Invalid successor stage")
    # Profile changes take this lock before run rows. Prepare can bind a newly fetched source.
    with db.connection() as connection:
        if "fetched_source" in result:
            lock_profiles(connection)
        job = owned(connection, job_id, token)
        if job is None:
            return False
        run_id = job["run_id"]
        if next_stage == "render" and job["stage"] == "assess":
            rerenders = connection.execute(
                "SELECT rerenders FROM runs WHERE id=%s", (run_id,)
            ).fetchone()
            if rerenders is None or rerenders["rerenders"] <= job["revision"]:
                raise ValueError("A rerender must have a durable budget reservation")
        register_artifacts(connection, run_id, artifacts, job["stage"])
        if job["stage"] == "prepare" and "fetched_source" in result:
            run = connection.execute(
                "SELECT source_metadata,profile_id FROM runs WHERE id=%s", (run_id,)
            ).fetchone()
            assert run is not None
            metadata = {**run["source_metadata"], **result["fetched_source"]}
            if run["profile_id"] is None:
                metadata, profile_id = bind_run_profile(connection, metadata)
            else:
                profile_id = run["profile_id"]
            connection.execute(
                "UPDATE runs SET source_metadata=%s,profile_id=%s WHERE id=%s",
                (Jsonb(metadata), profile_id, run_id),
            )
        if job["stage"] == "render":
            revision = connection.execute(
                "INSERT INTO clip_revisions(run_id,revision,artifact_id,decision,technical) VALUES(%s,%s,%s,%s,%s) RETURNING id",
                (
                    run_id,
                    job["revision"],
                    result["clip_artifact_id"],
                    Jsonb(result["decision"]),
                    Jsonb(result["technical"]),
                ),
            ).fetchone()
            assert revision is not None
            connection.execute(
                "UPDATE runs SET current_revision_id=%s,approved_revision_id=NULL WHERE id=%s",
                (revision["id"], run_id),
            )
        if job["stage"] == "assess":
            connection.execute(
                "UPDATE clip_revisions SET assessment=%s WHERE id=(SELECT current_revision_id FROM runs WHERE id=%s)",
                (Jsonb(result.get("assessment", {})), run_id),
            )
        revision_number = job["revision"] + int(job["stage"] == "assess" and next_stage == "render")
        disposition = result.get("disposition")
        if disposition is None and next_stage is None:
            decision = result.get("decision", {})
            disposition = decision.get("disposition") if isinstance(decision, dict) else None
        connection.execute(
            "UPDATE jobs SET status='succeeded',result=%s,lease_token=NULL,lease_until=NULL WHERE id=%s",
            (Jsonb(result), job_id),
        )
        connection.execute(
            "UPDATE invocations SET state='completed',finished_at=now() WHERE job_id=%s AND lease_token=%s AND state='reserved'",
            (job_id, token),
        )
        connection.execute(
            "UPDATE runs SET context=context || %s,state=%s,revision=%s,disposition=COALESCE(%s,disposition),updated_at=now() WHERE id=%s",
            (
                Jsonb(result),
                "queued" if next_stage else "succeeded",
                revision_number,
                disposition,
                run_id,
            ),
        )
        if next_stage:
            connection.execute(
                "INSERT INTO jobs(run_id,stage,revision) VALUES(%s,%s,%s)",
                (run_id, next_stage, revision_number),
            )
        record_event(
            connection, run_id, "completed", {"stage": job["stage"], "next_stage": next_stage}
        )
        return True

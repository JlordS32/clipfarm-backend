from datetime import datetime
from uuid import uuid4

from psycopg import Connection

from clip_factory.infrastructure.database import Database

from .policy import QueuePolicy
from .records import Row, lock_admission, record_event
from .resources import eligible_media_stages


def recover(connection: Connection[Row], policy: QueuePolicy, observed_at: datetime) -> None:
    # Wait on locked expired jobs instead of skipping them: an in-flight heartbeat or
    # completion is re-checked after it commits rather than dropped from capacity counts.
    expired = connection.execute(
        "SELECT * FROM jobs WHERE status='running' AND lease_until<=%s ORDER BY id FOR UPDATE",
        (observed_at,),
    ).fetchall()
    for job in expired:
        reservation = connection.execute(
            "UPDATE invocations SET state='ambiguous' WHERE job_id=%s AND state='reserved' RETURNING provider",
            (job["id"],),
        ).fetchone()
        state = (
            "blocked"
            if reservation
            else "failed"
            if job["attempts"] >= policy.max_attempts
            else "queued"
        )
        connection.execute(
            "UPDATE jobs SET status=%s,lease_token=NULL,lease_until=NULL,worker_id=NULL WHERE id=%s",
            (state, job["id"]),
        )
        connection.execute(
            "UPDATE runs SET state=%s,updated_at=now() WHERE id=%s", (state, job["run_id"])
        )
        if reservation:
            connection.execute(
                "UPDATE account_state SET state='blocked',reason='ambiguous_invocation',updated_at=now() WHERE provider=%s",
                (reservation["provider"],),
            )
        record_event(connection, job["run_id"], "lease_expired", {"state": state})
    aged = connection.execute(
        "UPDATE runs SET state='expired',updated_at=now() WHERE state IN ('queued','waiting_quota','auth_required','blocked') AND NOT EXISTS (SELECT 1 FROM invocations i JOIN jobs j ON j.id=i.job_id WHERE j.run_id=runs.id AND i.state IN ('reserved','ambiguous')) "
        "AND GREATEST(created_at, (SELECT max(e.created_at) FROM clip_edit_requests e WHERE e.run_id=runs.id), "
        "(context->'pass_recovery'->>'requested_at')::timestamptz) "
        "<clock_timestamp()-(%s * interval '1 second') RETURNING id",
        (policy.max_age_seconds,),
    ).fetchall()
    for run in aged:
        connection.execute(
            "UPDATE jobs SET status='expired' WHERE run_id=%s AND status IN ('queued','waiting_quota','auth_required','blocked')",
            (run["id"],),
        )
        record_event(connection, run["id"], "expired")


def claim(db: Database, policy: QueuePolicy, worker_id: str) -> Row | None:
    with db.connection() as connection:
        lock_admission(connection)

        # Recovery and capacity checks share one instant, so a lease that a concurrent
        # heartbeat extends is either recovered after re-check or counted as running.
        clock = connection.execute("SELECT clock_timestamp() AS observed_at").fetchone()
        assert clock is not None
        observed_at = clock["observed_at"]
        recover(connection, policy, observed_at)
        media_stages = eligible_media_stages(connection, policy, observed_at)

        job = connection.execute(
            "SELECT j.*,r.source_id,r.source_metadata,r.snapshot,r.context,r.stream_key,r.editorial_provider,"
            "e.edit_decision AS owner_edit_decision,e.captions AS owner_edit_captions,"
            "e.webcam_box AS owner_edit_webcam_box "
            "FROM jobs j JOIN runs r ON r.id=j.run_id "
            "JOIN streams s ON s.stream_key=r.stream_key "
            "LEFT JOIN clip_edit_requests e ON e.job_id=j.id "
            "WHERE j.status='queued' AND j.available_at<=now() AND r.state='queued' "
            "AND (j.stage=ANY(%s::text[]) OR (j.stage IN ('select','assess') "
            "AND (SELECT state FROM account_state WHERE provider=r.editorial_provider)='ready' "
            "AND NOT EXISTS (SELECT 1 FROM jobs active JOIN runs active_run ON active_run.id=active.run_id "
            "WHERE active_run.editorial_provider=r.editorial_provider AND active.status='running' "
            "AND active.stage IN ('select','assess') AND active.lease_until>%s) "
            "AND NOT EXISTS(SELECT 1 FROM invocations WHERE provider=r.editorial_provider "
            "AND state IN ('reserved','ambiguous')))) "
            "ORDER BY s.last_claim,j.available_at,j.id FOR UPDATE OF j,s SKIP LOCKED LIMIT 1",
            (media_stages, observed_at),
        ).fetchone()
        if job is None:
            return None
        token = str(uuid4())
        lease = connection.execute(
            "UPDATE jobs SET status='running',attempts=attempts+1,worker_id=%s,lease_token=%s,lease_until=clock_timestamp()+(%s * interval '1 second') WHERE id=%s RETURNING lease_until,attempts",
            (worker_id, token, policy.lease_seconds, job["id"]),
        ).fetchone()
        assert lease is not None
        connection.execute(
            "UPDATE streams SET last_claim=now() WHERE stream_key=%s", (job["stream_key"],)
        )
        connection.execute(
            "UPDATE runs SET state='running',updated_at=now() WHERE id=%s", (job["run_id"],)
        )
        record_event(
            connection, job["run_id"], "claimed", {"stage": job["stage"], "job_id": job["id"]}
        )
        return {**job, **lease, "lease_token": token}


def owned(connection: Connection[Row], job_id: int, token: str) -> Row | None:
    # Lock the job before its run, matching claim, recovery and cancel, so lease outcomes
    # that skip the admission lock cannot deadlock against them.
    job = connection.execute(
        "SELECT * FROM jobs WHERE id=%s AND lease_token=%s AND status='running' AND lease_until>clock_timestamp() FOR UPDATE",
        (job_id, token),
    ).fetchone()
    if job is None:
        return None
    run = connection.execute(
        "SELECT source_id,editorial_provider,context FROM runs WHERE id=%s AND state='running' FOR UPDATE",
        (job["run_id"],),
    ).fetchone()
    return {**job, **run} if run else None


def heartbeat(db: Database, policy: QueuePolicy, job_id: int, token: str) -> bool:
    with db.connection() as connection:
        extended = connection.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()+(%s * interval '1 second') "
            "WHERE id=%s AND lease_token=%s AND status='running' AND lease_until>clock_timestamp() "
            "AND EXISTS(SELECT 1 FROM runs r WHERE r.id=jobs.run_id AND r.state='running') "
            "RETURNING id",
            (policy.lease_seconds, job_id, token),
        ).fetchone()
        return extended is not None

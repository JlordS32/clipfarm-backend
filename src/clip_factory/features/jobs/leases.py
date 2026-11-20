from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from psycopg import Connection

from .records import ADMISSION_LOCK, Row, event
from .resources import eligible_media_stages

if TYPE_CHECKING:
    from .queue import JobQueue


def _recover(queue: JobQueue, connection: Connection[Row]) -> None:
    expired = connection.execute(
        "SELECT * FROM jobs WHERE status='running' AND lease_until<=clock_timestamp() ORDER BY id FOR UPDATE SKIP LOCKED"
    ).fetchall()
    for job in expired:
        reservation = connection.execute(
            "UPDATE invocations SET state='ambiguous' WHERE job_id=%s AND state='reserved' RETURNING id",
            (job["id"],),
        ).fetchone()
        state = (
            "blocked"
            if reservation
            else "failed"
            if job["attempts"] >= queue.policy.max_attempts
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
                "UPDATE account_state SET state='blocked',reason='ambiguous_invocation',updated_at=now() WHERE id=1"
            )
        event(connection, job["run_id"], "lease_expired", {"state": state})
    aged = connection.execute(
        "UPDATE runs SET state='expired',updated_at=now() WHERE state IN ('queued','waiting_quota','auth_required','blocked') AND NOT EXISTS (SELECT 1 FROM invocations i JOIN jobs j ON j.id=i.job_id WHERE j.run_id=runs.id AND i.state IN ('reserved','ambiguous')) AND created_at<clock_timestamp()-(%s * interval '1 second') RETURNING id",
        (queue.policy.max_age_seconds,),
    ).fetchall()
    for run in aged:
        connection.execute(
            "UPDATE jobs SET status='expired' WHERE run_id=%s AND status IN ('queued','waiting_quota','auth_required','blocked')",
            (run["id"],),
        )
        event(connection, run["id"], "expired")


def claim(queue: JobQueue, worker_id: str) -> Row | None:
    with queue.db.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
        queue._recover(connection)
        media_stages = eligible_media_stages(connection, queue.policy)
        job = connection.execute(
            "SELECT j.*,r.source_id,r.source_metadata,r.snapshot,r.context,r.stream_key "
            "FROM jobs j JOIN runs r ON r.id=j.run_id "
            "JOIN streams s ON s.stream_key=r.stream_key "
            "WHERE j.status='queued' AND j.available_at<=now() AND r.state='queued' "
            "AND (j.stage=ANY(%s::text[]) OR (j.stage IN ('select','assess') "
            "AND (SELECT state FROM account_state WHERE id=1)='ready' "
            "AND NOT EXISTS (SELECT 1 FROM jobs active WHERE active.status='running' "
            "AND active.stage IN ('select','assess') AND active.lease_until>clock_timestamp()) "
            "AND NOT EXISTS(SELECT 1 FROM invocations WHERE state IN ('reserved','ambiguous')))) "
            "ORDER BY s.last_claim,j.available_at,j.id FOR UPDATE OF j,s SKIP LOCKED LIMIT 1",
            (media_stages,),
        ).fetchone()
        if job is None:
            return None
        token = str(uuid4())
        lease = connection.execute(
            "UPDATE jobs SET status='running',attempts=attempts+1,worker_id=%s,lease_token=%s,lease_until=clock_timestamp()+(%s * interval '1 second') WHERE id=%s RETURNING lease_until,attempts",
            (worker_id, token, queue.policy.lease_seconds, job["id"]),
        ).fetchone()
        assert lease is not None
        connection.execute(
            "UPDATE streams SET last_claim=now() WHERE stream_key=%s", (job["stream_key"],)
        )
        connection.execute(
            "UPDATE runs SET state='running',updated_at=now() WHERE id=%s", (job["run_id"],)
        )
        event(connection, job["run_id"], "claimed", {"stage": job["stage"], "job_id": job["id"]})
        return {**job, **lease, "lease_token": token}


def _owned(queue: JobQueue, connection: Connection[Row], job_id: int, token: str) -> Row | None:
    connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
    return connection.execute(
        "SELECT j.* FROM jobs j JOIN runs r ON r.id=j.run_id WHERE j.id=%s AND j.lease_token=%s AND j.status='running' AND j.lease_until>clock_timestamp() AND r.state='running' FOR UPDATE OF j,r",
        (job_id, token),
    ).fetchone()


def heartbeat(queue: JobQueue, job_id: int, token: str) -> bool:
    with queue.db.connection() as connection:
        if queue._owned(connection, job_id, token) is None:
            return False
        connection.execute(
            "UPDATE jobs SET lease_until=clock_timestamp()+(%s * interval '1 second') WHERE id=%s",
            (queue.policy.lease_seconds, job_id),
        )
        return True

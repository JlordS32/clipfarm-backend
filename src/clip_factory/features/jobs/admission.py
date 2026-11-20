from __future__ import annotations

from typing import TYPE_CHECKING

from .policy import MODEL_STAGES, WAIT_STATES
from .records import ADMISSION_LOCK, Row, event

if TYPE_CHECKING:
    from .queue import JobQueue


def reserve_invocation(queue: JobQueue, job_id: int, token: str, workspace: str) -> int:
    with queue.db.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
        job = queue._owned(connection, job_id, token)
        if job is None or job["stage"] not in MODEL_STAGES:
            raise ValueError("Invocation requires a valid model job lease")
        account = connection.execute("SELECT state FROM account_state WHERE id=1").fetchone()
        if account is None or account["state"] != "ready":
            raise RuntimeError("Model account is blocked")
        if connection.execute(
            "SELECT 1 FROM invocations WHERE state IN ('reserved','ambiguous')"
        ).fetchone():
            raise RuntimeError("Model account invocation slot is occupied")
        run = connection.execute(
            "SELECT source_id FROM runs WHERE id=%s", (job["run_id"],)
        ).fetchone()
        assert run is not None
        count = connection.execute(
            "SELECT count(*) AS count FROM invocations WHERE source_id=%s", (run["source_id"],)
        ).fetchone()
        assert count is not None
        if count["count"] >= queue.policy.max_invocations_per_source:
            raise RuntimeError("Source invocation budget exhausted")
        row = connection.execute(
            "INSERT INTO invocations(source_id,job_id,lease_token,workspace) VALUES(%s,%s,%s,%s) RETURNING id",
            (run["source_id"], job_id, token, workspace),
        ).fetchone()
        assert row is not None
        event(connection, job["run_id"], "invocation_reserved", {"invocation_id": row["id"]})
        return int(row["id"])


def reserve_rerender(queue: JobQueue, job_id: int, token: str) -> bool:
    with queue.db.connection() as connection:
        job = queue._owned(connection, job_id, token)
        if job is None or job["stage"] != "assess":
            return False
        count = connection.execute(
            "SELECT count(*) AS count FROM invocations WHERE source_id=(SELECT source_id FROM runs WHERE id=%s)",
            (job["run_id"],),
        ).fetchone()
        if count is not None and count["count"] >= queue.policy.max_invocations_per_source:
            return False
        return (
            connection.execute(
                "UPDATE runs SET rerenders=rerenders+1 WHERE id=%s AND rerenders<%s RETURNING id",
                (job["run_id"], queue.policy.max_rerenders),
            ).fetchone()
            is not None
        )


def set_account_state(queue: JobQueue, state: str, reason: str, reset_at: str | None = None) -> Row:
    if state not in WAIT_STATES | {"ready"}:
        raise ValueError("Invalid account state")
    with queue.db.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
        row = connection.execute(
            "UPDATE account_state SET state=%s,reason=%s,reset_at=%s,updated_at=now() WHERE id=1 RETURNING *",
            (state, reason, reset_at),
        ).fetchone()
        assert row is not None
        event(connection, None, "account_state", {"state": state})
        return row


def account_status(queue: JobQueue) -> Row:
    with queue.db.connection() as connection:
        row = connection.execute(
            "SELECT a.*, (SELECT count(*) FROM invocations WHERE state IN ('reserved','ambiguous')) AS active_invocations FROM account_state a WHERE id=1"
        ).fetchone()
        assert row is not None
        return row


def resume_account(queue: JobQueue) -> Row:
    with queue.db.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
        if connection.execute(
            "SELECT 1 FROM invocations WHERE state IN ('reserved','ambiguous')"
        ).fetchone():
            raise ValueError("Reconcile active or ambiguous invocation before resume")
        connection.execute(
            "UPDATE jobs SET status='queued',available_at=now() WHERE status IN ('waiting_quota','auth_required')"
        )
        connection.execute(
            "UPDATE runs SET state='queued',updated_at=now() WHERE state IN ('waiting_quota','auth_required')"
        )
        row = connection.execute(
            "UPDATE account_state SET state='ready',reason=NULL,reset_at=NULL,updated_at=now() WHERE id=1 RETURNING *"
        ).fetchone()
        assert row is not None
        event(connection, None, "account_resumed")
        return row


def reconcile_invocation(queue: JobQueue, invocation_id: int, outcome: str) -> Row:
    if outcome not in {"completed", "failed", "not_started"}:
        raise ValueError("Explicit known invocation outcome required")
    with queue.db.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))
        row = connection.execute(
            "UPDATE invocations SET state=%s,finished_at=now() WHERE id=%s AND state='ambiguous' RETURNING id,job_id,state,finished_at",
            (outcome, invocation_id),
        ).fetchone()
        if row is None:
            raise ValueError("Invocation is not ambiguous")
        event(
            connection,
            None,
            "invocation_reconciled",
            {"invocation_id": invocation_id, "outcome": outcome},
        )
        return row

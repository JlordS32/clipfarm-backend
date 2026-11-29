from clip_factory.infrastructure.database import Database
from clip_factory.limits import NO_EDITOR_MODEL

from .errors import InvocationBudgetExhausted, InvocationSlotOccupied, ModelAccountUnavailable
from .leases import owned
from .passes import ASK_AGAIN, PASS_CONTEXT
from .policy import MODEL_STAGES, WAIT_STATES, QueuePolicy
from .records import Row, lock_admission, record_event, register_accounts


def reserve_invocation(
    db: Database, policy: QueuePolicy, job_id: int, token: str, workspace: str
) -> int:
    with db.connection() as connection:
        lock_admission(connection)
        job = owned(connection, job_id, token)
        if job is None or job["stage"] not in MODEL_STAGES:
            raise ValueError("Invocation requires a valid model job lease")
        provider = job["editorial_provider"]
        account = connection.execute(
            "SELECT state FROM account_state WHERE provider=%s", (provider,)
        ).fetchone()
        if account is None or account["state"] != "ready":
            raise ModelAccountUnavailable("Model account is blocked")
        if connection.execute(
            "SELECT 1 FROM invocations WHERE provider=%s AND state IN ('reserved','ambiguous')",
            (provider,),
        ).fetchone():
            raise InvocationSlotOccupied("Model account invocation slot is occupied")
        count = connection.execute(
            "SELECT count(*) AS count, "
            "count(*) FILTER(WHERE job_id=%s AND state<>'not_started') AS used_by_job "
            "FROM invocations WHERE source_id=%s",
            (job_id, job["source_id"]),
        ).fetchone()
        assert count is not None
        if job["context"].get(PASS_CONTEXT, {}).get("action") == ASK_AGAIN and count["used_by_job"]:
            raise InvocationBudgetExhausted("This request already used its editor call")
        if count["count"] >= policy.max_invocations_per_source:
            raise InvocationBudgetExhausted("Source invocation budget exhausted")
        row = connection.execute(
            "INSERT INTO invocations(source_id,job_id,lease_token,workspace,provider) "
            "VALUES(%s,%s,%s,%s,%s) RETURNING id",
            (job["source_id"], job_id, token, workspace, provider),
        ).fetchone()
        assert row is not None
        record_event(
            connection,
            job["run_id"],
            "invocation_reserved",
            {"invocation_id": row["id"], "provider": provider},
        )
        return int(row["id"])


def reserve_rerender(db: Database, policy: QueuePolicy, job_id: int, token: str) -> bool:
    # The budget read here is advisory; the assess invocation that follows a rerender is
    # re-checked by reserve_invocation under the admission lock.
    with db.connection() as connection:
        job = owned(connection, job_id, token)
        if job is None or job["stage"] != "assess":
            return False
        count = connection.execute(
            "SELECT count(*) AS count FROM invocations WHERE source_id=(SELECT source_id FROM runs WHERE id=%s)",
            (job["run_id"],),
        ).fetchone()
        if count is not None and count["count"] >= policy.max_invocations_per_source:
            return False
        return (
            connection.execute(
                "UPDATE runs SET rerenders=rerenders+1 WHERE id=%s AND rerenders<%s RETURNING id",
                (job["run_id"], policy.max_rerenders),
            ).fetchone()
            is not None
        )


def set_account_state(
    db: Database, provider: str, state: str, reason: str, reset_at: str | None = None
) -> Row:
    if state not in WAIT_STATES | {"ready"}:
        raise ValueError("Invalid account state")
    with db.connection() as connection:
        lock_admission(connection)
        row = connection.execute(
            "UPDATE account_state SET state=%s,reason=%s,reset_at=%s,updated_at=now() "
            "WHERE provider=%s RETURNING *",
            (state, reason, reset_at, provider),
        ).fetchone()
        if row is None:
            raise LookupError("Editorial provider account not found")
        record_event(connection, None, "account_state", {"state": state, "provider": provider})
        return row


def account_statuses(db: Database) -> dict[str, Row]:
    with db.connection() as connection:
        rows = connection.execute(
            "SELECT a.*, (SELECT count(*) FROM invocations "
            "WHERE provider=a.provider AND state IN ('reserved','ambiguous')) AS active_invocations, "
            "(SELECT count(*) FROM invocations "
            "WHERE provider=a.provider AND state='ambiguous') AS unresolved_invocations, "
            # Clip jobs still bound to this editor, so a paused editor nobody chose can stay out of sight.
            "(SELECT count(*) FROM runs WHERE editorial_provider=a.provider AND deleted_at IS NULL "
            "AND state IN ('queued','running','waiting_quota','auth_required','blocked') "
            f"AND snapshot->>'model' IS DISTINCT FROM '{NO_EDITOR_MODEL}') AS waiting_runs "
            "FROM account_state a ORDER BY a.provider"
        ).fetchall()
        return {row["provider"]: row for row in rows}


def account_status(db: Database, provider: str) -> Row:
    accounts = account_statuses(db)
    if provider not in accounts:
        raise LookupError("Editorial provider account not found")
    return accounts[provider]


def switch_credential_mode(db: Database, provider: str, mode: str) -> None:
    with db.connection() as connection:
        lock_admission(connection)
        busy = connection.execute(
            "SELECT EXISTS (SELECT 1 FROM invocations WHERE provider=%s "
            "AND state IN ('reserved','ambiguous')) OR EXISTS (SELECT 1 FROM jobs j "
            "JOIN runs r ON r.id=j.run_id WHERE r.editorial_provider=%s "
            "AND j.stage=ANY(%s::text[]) AND j.status='running' "
            "AND j.lease_until>clock_timestamp()) AS busy",
            (provider, provider, list(MODEL_STAGES)),
        ).fetchone()
        if busy and busy["busy"]:
            raise ValueError("Wait for editorial calls to finish or reconcile an unresolved call")
        register_accounts(connection, [provider])
        connection.execute(
            "UPDATE account_state SET credential_mode=%s WHERE provider=%s", (mode, provider)
        )
        record_event(
            connection,
            None,
            "editorial_credential_mode_changed",
            {"provider": provider, "credential_mode": mode},
        )


def resume_account(db: Database, provider: str, *, retry_unresolved: bool = False) -> Row:
    """Let a paused provider admit work again. With `retry_unresolved` the owner accepts that requests whose
    outcome is unknown may run again: they are recorded as failed and their jobs are queued to retry."""
    with db.connection() as connection:
        lock_admission(connection)
        if retry_unresolved:
            unresolved = connection.execute(
                "UPDATE invocations SET state='failed',finished_at=now() "
                "WHERE provider=%s AND state='ambiguous' RETURNING id,job_id",
                (provider,),
            ).fetchall()
            job_ids = [invocation["job_id"] for invocation in unresolved]
            if job_ids:
                connection.execute(
                    "UPDATE jobs SET status='queued',lease_token=NULL,lease_until=NULL,available_at=now() "
                    "WHERE id=ANY(%s) AND status='blocked'",
                    (job_ids,),
                )
                connection.execute(
                    "UPDATE runs SET state='queued',updated_at=now() WHERE state='blocked' "
                    "AND id IN (SELECT run_id FROM jobs WHERE id=ANY(%s))",
                    (job_ids,),
                )
            for invocation in unresolved:
                record_event(
                    connection,
                    None,
                    "invocation_reconciled",
                    {"invocation_id": invocation["id"], "outcome": "failed", "provider": provider},
                )
        if connection.execute(
            "SELECT 1 FROM invocations WHERE provider=%s AND state IN ('reserved','ambiguous')",
            (provider,),
        ).fetchone():
            raise ValueError("Reconcile active or ambiguous invocation before resume")
        connection.execute(
            "UPDATE jobs SET status='queued',available_at=now() WHERE status IN ('waiting_quota','auth_required') "
            "AND run_id IN (SELECT id FROM runs WHERE editorial_provider=%s)",
            (provider,),
        )
        connection.execute(
            "UPDATE runs SET state='queued',updated_at=now() WHERE state IN ('waiting_quota','auth_required') "
            "AND editorial_provider=%s",
            (provider,),
        )
        row = connection.execute(
            "UPDATE account_state SET state='ready',reason=NULL,reset_at=NULL,updated_at=now() "
            "WHERE provider=%s RETURNING *",
            (provider,),
        ).fetchone()
        if row is None:
            raise LookupError("Editorial provider account not found")
        record_event(connection, None, "account_resumed", {"provider": provider})
        return row


def reconcile_invocation(db: Database, invocation_id: int, outcome: str) -> Row:
    if outcome not in {"completed", "failed", "not_started"}:
        raise ValueError("Explicit known invocation outcome required")
    with db.connection() as connection:
        lock_admission(connection)
        row = connection.execute(
            "UPDATE invocations SET state=%s,finished_at=now() WHERE id=%s AND state='ambiguous' "
            "RETURNING id,job_id,state,finished_at,provider",
            (outcome, invocation_id),
        ).fetchone()
        if row is None:
            raise ValueError("Invocation is not ambiguous")
        record_event(
            connection,
            None,
            "invocation_reconciled",
            {"invocation_id": invocation_id, "outcome": outcome, "provider": row["provider"]},
        )
        return row

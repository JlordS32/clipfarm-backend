from collections.abc import Callable

from psycopg import Connection

from clip_factory.infrastructure.database import Database

from . import admission, leases, outcomes, queries, submission
from .policy import QueuePolicy
from .records import Row


class JobQueue:
    def __init__(self, db: Database, policy: QueuePolicy | None = None) -> None:
        self.db = db
        self.policy = policy or QueuePolicy()

    def submit(
        self,
        source_id: str,
        source_metadata: Row,
        snapshot: Row,
        stream_key: str,
        idempotency_key: str,
        *,
        admission_guard: Callable[[Connection[Row]], None] | None = None,
    ) -> Row:
        return submission.submit(
            self,
            source_id,
            source_metadata,
            snapshot,
            stream_key,
            idempotency_key,
            admission_guard=admission_guard,
        )

    def _recover(self, connection: Connection[Row]) -> None:
        return leases._recover(self, connection)

    def claim(self, worker_id: str) -> Row | None:
        return leases.claim(self, worker_id)

    def _owned(self, connection: Connection[Row], job_id: int, token: str) -> Row | None:
        return leases._owned(self, connection, job_id, token)

    def heartbeat(self, job_id: int, token: str) -> bool:
        return leases.heartbeat(self, job_id, token)

    def fail(
        self, job_id: int, token: str, state: str, error: Row, retry_seconds: int | None = None
    ) -> bool:
        return outcomes.fail(self, job_id, token, state, error, retry_seconds)

    def reserve_invocation(self, job_id: int, token: str, workspace: str) -> int:
        return admission.reserve_invocation(self, job_id, token, workspace)

    def reserve_rerender(self, job_id: int, token: str) -> bool:
        return admission.reserve_rerender(self, job_id, token)

    def cancel(self, run_id: str) -> Row:
        return outcomes.cancel(self, run_id)

    def retry(self, run_id: str) -> Row:
        return outcomes.retry(self, run_id)

    def set_account_state(self, state: str, reason: str, reset_at: str | None = None) -> Row:
        return admission.set_account_state(self, state, reason, reset_at)

    def account_status(self) -> Row:
        return admission.account_status(self)

    def resume_account(self) -> Row:
        return admission.resume_account(self)

    def reconcile_invocation(self, invocation_id: int, outcome: str) -> Row:
        return admission.reconcile_invocation(self, invocation_id, outcome)

    def get_run(self, run_id: str) -> Row | None:
        return queries.get_run(self, run_id)

    def list_runs(self, limit: int = 50, before: str | None = None) -> list[Row]:
        return queries.list_runs(self, limit, before)

    def events(self, limit: int = 50, before: int | None = None) -> list[Row]:
        return queries.events(self, limit, before)

    def get_artifact(self, artifact_id: str) -> Row | None:
        return queries.get_artifact(self, artifact_id)

    def list_artifacts(self, run_id: str | None = None) -> list[Row]:
        return queries.list_artifacts(self, run_id)

    def _artifacts(
        self, connection: Connection[Row], run_id: str, artifacts: list[Row], purpose: str
    ) -> None:
        return submission._artifacts(self, connection, run_id, artifacts, purpose)

    def complete(
        self, job_id: int, token: str, result: Row, artifacts: list[Row], next_stage: str | None
    ) -> bool:
        return outcomes.complete(self, job_id, token, result, artifacts, next_stage)

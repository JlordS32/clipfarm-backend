from collections.abc import Callable

from psycopg import Connection

from clip_factory.infrastructure.database import Database

from . import admission, leases, outcomes, passes, queries, reassignment, submission
from .policy import LEGACY_EDITORIAL_PROVIDER, QueuePolicy
from .records import Row, register_accounts


class JobQueue:
    def __init__(
        self,
        db: Database,
        policy: QueuePolicy | None = None,
        *,
        runtime_provider: Callable[[str], str] | None = None,
    ) -> None:
        self.db = db
        self.policy = policy or QueuePolicy()
        self.runtime_provider = runtime_provider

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
        runtime = snapshot.get("editorial_runtime")
        provider = (
            self.runtime_provider(runtime)
            if self.runtime_provider is not None and runtime is not None
            else LEGACY_EDITORIAL_PROVIDER
        )
        return submission.submit(
            self.db,
            self.policy,
            source_id,
            source_metadata,
            snapshot,
            stream_key,
            idempotency_key,
            editorial_provider=provider,
            admission_guard=admission_guard,
        )

    def claim(self, worker_id: str) -> Row | None:
        return leases.claim(self.db, self.policy, worker_id)

    def heartbeat(self, job_id: int, token: str) -> bool:
        return leases.heartbeat(self.db, self.policy, job_id, token)

    def fail(
        self, job_id: int, token: str, state: str, error: Row, retry_seconds: int | None = None
    ) -> bool:
        return outcomes.fail(self.db, self.policy, job_id, token, state, error, retry_seconds)

    def reserve_invocation(self, job_id: int, token: str, workspace: str) -> int:
        return admission.reserve_invocation(self.db, self.policy, job_id, token, workspace)

    def reserve_rerender(self, job_id: int, token: str) -> bool:
        return admission.reserve_rerender(self.db, self.policy, job_id, token)

    def cancel(self, run_id: str) -> Row:
        return outcomes.cancel(self.db, run_id)

    def retry(self, run_id: str) -> Row:
        return outcomes.retry(self.db, self.policy, run_id)

    def recover_pass(self, run_id: str, command: passes.PassRecovery) -> Row:
        return passes.recover_pass(self.db, self.policy, run_id, command)

    def set_account_state(
        self,
        state: str,
        reason: str,
        reset_at: str | None = None,
        *,
        provider: str = LEGACY_EDITORIAL_PROVIDER,
    ) -> Row:
        return admission.set_account_state(self.db, provider, state, reason, reset_at)

    def account_status(self, provider: str = LEGACY_EDITORIAL_PROVIDER) -> Row:
        return admission.account_status(self.db, provider)

    def account_statuses(self) -> dict[str, Row]:
        return admission.account_statuses(self.db)

    def switch_credential_mode(self, provider: str, mode: str) -> None:
        admission.switch_credential_mode(self.db, provider, mode)

    def register_accounts(self, providers: list[str]) -> None:
        with self.db.connection() as connection:
            register_accounts(connection, providers)

    def resume_account(
        self, provider: str = LEGACY_EDITORIAL_PROVIDER, *, retry_unresolved: bool = False
    ) -> Row:
        return admission.resume_account(self.db, provider, retry_unresolved=retry_unresolved)

    def move_waiting_runs(
        self, from_provider: str, to_provider: str, runtime: str, model: str
    ) -> Row:
        return reassignment.move_waiting_runs(self.db, from_provider, to_provider, runtime, model)

    def reconcile_invocation(self, invocation_id: int, outcome: str) -> Row:
        return admission.reconcile_invocation(self.db, invocation_id, outcome)

    def get_run(self, run_id: str) -> Row | None:
        return queries.get_run(self.db, run_id)

    def run_summaries(self, run_ids: list[str]) -> list[Row]:
        return queries.run_summaries(self.db, run_ids)

    def list_runs(
        self,
        limit: int = 50,
        before: str | None = None,
        profile_id: str | None = None,
        group: queries.JobGroup | None = None,
    ) -> list[Row]:
        return queries.list_runs(self.db, limit, before, profile_id, group)

    def run_counts(self, profile_id: str | None) -> dict[str, int]:
        return queries.run_counts(self.db, profile_id)

    def events(self, limit: int = 50, before: int | None = None) -> list[Row]:
        return queries.events(self.db, limit, before)

    def get_artifact(self, artifact_id: str) -> Row | None:
        return queries.get_artifact(self.db, artifact_id)

    def list_artifacts(self, run_id: str | None = None) -> list[Row]:
        return queries.list_artifacts(self.db, run_id)

    def complete(
        self, job_id: int, token: str, result: Row, artifacts: list[Row], next_stage: str | None
    ) -> bool:
        return outcomes.complete(self.db, job_id, token, result, artifacts, next_stage)

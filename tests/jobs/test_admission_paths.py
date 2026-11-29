import unittest
from typing import Any
from uuid import uuid4

from clip_factory.features.imports import pipeline_snapshot
from clip_factory.features.jobs import (
    InvocationBudgetExhausted,
    InvocationSlotOccupied,
    JobQueue,
    ModelAccountUnavailable,
    QueuePolicy,
)
from tests.support.postgres import IsolatedSchema, requires_postgres


@requires_postgres
class AdmissionPathTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("admission")
        self.addCleanup(schema.close)
        self.queue = JobQueue(schema.db, QueuePolicy(max_invocations_per_source=1))
        self.queue.register_accounts(["codex"])

    def select_job(self) -> dict[str, Any]:
        key = uuid4().hex
        self.queue.submit(key, {"artifacts": []}, pipeline_snapshot("m"), "fixture", key)
        prepare = self.queue.claim("prepare")
        assert prepare is not None
        self.prepare = prepare
        self.assertTrue(
            self.queue.complete(prepare["id"], prepare["lease_token"], {}, [], "select")
        )
        select = self.queue.claim("select")
        assert select is not None and select["stage"] == "select"
        return select

    def test_only_a_model_stage_lease_can_reserve(self) -> None:
        select = self.select_job()
        with self.assertRaises(ValueError):
            self.queue.reserve_invocation(self.prepare["id"], self.prepare["lease_token"], "w")
        with self.assertRaises(ValueError):
            self.queue.reserve_invocation(select["id"], "stale-token", "w")
        self.assertFalse(self.queue.reserve_rerender(select["id"], select["lease_token"]))

    def test_a_paused_account_blocks_calls_until_resumed(self) -> None:
        select = self.select_job()
        self.queue.set_account_state("waiting_quota", "usage_limit_reached")
        with self.assertRaises(ModelAccountUnavailable):
            self.queue.reserve_invocation(select["id"], select["lease_token"], "w")
        self.assertEqual(self.queue.resume_account()["state"], "ready")
        self.assertGreater(
            self.queue.reserve_invocation(select["id"], select["lease_token"], "w"), 0
        )

    def test_one_call_at_a_time_and_a_per_source_budget(self) -> None:
        select = self.select_job()
        invocation = self.queue.reserve_invocation(select["id"], select["lease_token"], "w")
        with self.assertRaises(InvocationSlotOccupied):
            self.queue.reserve_invocation(select["id"], select["lease_token"], "w")
        # Finishing the call frees the account slot; the source has still used its one allowed call.
        with self.queue.db.connection() as connection:
            connection.execute(
                "UPDATE invocations SET state='completed' WHERE id=%s", (invocation,)
            )
        with self.assertRaises(InvocationBudgetExhausted):
            self.queue.reserve_invocation(select["id"], select["lease_token"], "w")

    def test_account_changes_check_their_inputs(self) -> None:
        with self.assertRaises(ValueError):
            self.queue.set_account_state("asleep", "invented")
        with self.assertRaises(LookupError):
            self.queue.set_account_state("ready", "reset", provider="unknown")
        with self.assertRaises(LookupError):
            self.queue.account_status("unknown")


if __name__ == "__main__":
    unittest.main()

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.features.clips import ClipReviews
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.infrastructure.database import MIGRATIONS

SOURCE_ARTIFACT = {"id": "a" * 64, "size_bytes": 10, "kind": "source"}
CLIP_ARTIFACT = {"id": "b" * 64, "size_bytes": 20, "kind": "clip"}
TEST_PROVIDERS = {"codex-v1": "codex", "other-v1": "other"}


@requires_postgres
class PostgresQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("queue_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute("TRUNCATE streams,account_state RESTART IDENTITY CASCADE")
            connection.execute("INSERT INTO account_state(id) VALUES(1)")
        self.queue = JobQueue(self.db)

    def submit(
        self, source: str = "source", stream: str = "stream", **snapshot: Any
    ) -> dict[str, Any]:
        return self.queue.submit(
            source, {"artifacts": [SOURCE_ARTIFACT]}, snapshot, stream, str(uuid4())
        )

    def claim(self) -> dict[str, Any]:
        job = self.queue.claim("test-worker")
        assert job is not None
        return job

    def prepare(self) -> dict[str, Any]:
        job = self.claim()
        self.assertTrue(
            self.queue.complete(
                job["id"],
                job["lease_token"],
                {"packet_artifact_id": SOURCE_ARTIFACT["id"]},
                [],
                "select",
            )
        )
        return self.claim()

    def expire(self, job: dict[str, Any]) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE jobs SET lease_until=now()-interval '1 second' WHERE id=%s", (job["id"],)
            )

    def test_matching_submissions_reuse_run_and_all_command_keys_remain_bound(self) -> None:
        key = str(uuid4())
        run = self.queue.submit("source", {}, {"version": 1}, "stream", key)
        other_key = str(uuid4())
        duplicate = self.queue.submit("source", {}, {"version": 1}, "stream", other_key)
        self.assertEqual(run["id"], duplicate["id"])
        for bound in (key, other_key):
            with self.assertRaises(ValueError):
                self.queue.submit("different-source", {}, {"version": 1}, "stream", bound)
        self.assertNotEqual(run["id"], self.submit(version=2)["id"])

    def test_concurrent_claims_and_fair_stream_rotation(self) -> None:
        self.queue = JobQueue(self.db, QueuePolicy(max_running_prepare=8, max_running_media=8))
        expected = {
            self.submit(source=f"source-{index}", stream=f"stream-{index}")["id"]
            for index in range(8)
        }
        with ThreadPoolExecutor(max_workers=8) as workers:
            claims = list(workers.map(self.queue.claim, (f"worker-{index}" for index in range(8))))
        self.assertEqual({job["run_id"] for job in claims if job}, expected)
        self.assertEqual(len({job["lease_token"] for job in claims if job}), len(expected))
        self.assertIsNone(self.queue.claim("empty"))

    def test_expired_media_lease_reclaims_and_fences_old_worker(self) -> None:
        self.submit()
        old = self.claim()
        self.expire(old)
        self.assertFalse(self.queue.heartbeat(old["id"], old["lease_token"]))
        new = self.claim()
        self.assertEqual(new["id"], old["id"])
        self.assertNotEqual(new["lease_token"], old["lease_token"])
        self.assertFalse(self.queue.complete(old["id"], old["lease_token"], {}, [], None))
        self.assertEqual(new["attempts"], 2)

    def test_expired_reserved_model_call_blocks_until_explicit_reconciliation(self) -> None:
        run = self.submit()
        job = self.prepare()
        invocation = self.queue.reserve_invocation(
            job["id"], job["lease_token"], "private-workspace"
        )
        self.expire(job)
        self.assertIsNone(self.queue.claim("replacement"))
        self.assertEqual(self.queue.get_run(run["id"])["state"], "blocked")  # type: ignore[index]
        with self.assertRaises(ValueError):
            self.queue.resume_account()
        with self.assertRaises(ValueError):
            self.queue.retry(run["id"])
        self.queue.reconcile_invocation(invocation, "not_started")
        self.queue.resume_account()
        self.queue.retry(run["id"])
        recovered = self.claim()
        self.assertEqual(recovered["attempts"], 2)

    def test_reported_ambiguous_failure_keeps_reservation(self) -> None:
        self.submit()
        job = self.prepare()
        invocation = self.queue.reserve_invocation(
            job["id"], job["lease_token"], "private-workspace"
        )
        self.assertTrue(
            self.queue.fail(job["id"], job["lease_token"], "blocked", {"ambiguous": True})
        )
        self.assertEqual(self.queue.account_status()["active_invocations"], 1)
        self.queue.reconcile_invocation(invocation, "failed")
        self.queue.resume_account()

    def test_quota_waits_do_not_consume_retry_budget_but_calls_still_count(self) -> None:
        self.submit()
        job = self.prepare()
        for _ in range(3):
            self.queue.reserve_invocation(job["id"], job["lease_token"], "private-workspace")
            self.queue.fail(job["id"], job["lease_token"], "waiting_quota", {})
            self.queue.resume_account()
            job = self.claim()
            self.assertEqual(job["attempts"], 1)
        with self.assertRaisesRegex(RuntimeError, "budget"):
            self.queue.reserve_invocation(job["id"], job["lease_token"], "private-workspace")

    def test_resume_can_retry_an_unresolved_request(self) -> None:
        run = self.submit()
        job = self.prepare()
        self.queue.reserve_invocation(job["id"], job["lease_token"], "private-workspace")
        self.queue.fail(job["id"], job["lease_token"], "blocked", {"ambiguous": True})
        status = self.queue.account_status()
        self.assertEqual((status["active_invocations"], status["unresolved_invocations"]), (1, 1))
        with self.assertRaises(ValueError):
            self.queue.resume_account()
        self.assertEqual(self.queue.resume_account(retry_unresolved=True)["state"], "ready")
        self.assertEqual(self.queue.account_status()["unresolved_invocations"], 0)
        self.assertEqual(self.queue.get_run(run["id"])["state"], "queued")  # type: ignore[index]
        self.assertEqual(self.claim()["run_id"], run["id"])

    def test_quota_failure_records_the_reported_reset_time(self) -> None:
        self.submit()
        job = self.prepare()
        self.queue.reserve_invocation(job["id"], job["lease_token"], "private-workspace")
        self.queue.fail(
            job["id"],
            job["lease_token"],
            "waiting_quota",
            {"reset_at": "2026-11-29T12:39:00+11:00"},
        )
        status = self.queue.account_status()
        self.assertEqual(status["state"], "waiting_quota")
        self.assertEqual(status["reset_at"], datetime.fromisoformat("2026-11-29T12:39:00+11:00"))

    def test_waiting_runs_move_to_another_editor_until_an_editor_has_answered(self) -> None:
        self.queue = JobQueue(self.db, runtime_provider=TEST_PROVIDERS.__getitem__)
        self.queue.register_accounts(["codex", "other"])
        self.queue.resume_account("other")
        waiting = self.submit(editorial_runtime="codex-v1", model="codex-model")
        job = self.prepare()
        self.queue.reserve_invocation(job["id"], job["lease_token"], "codex-work")
        self.queue.fail(job["id"], job["lease_token"], "waiting_quota", {})
        queued = self.submit(source="second", editorial_runtime="codex-v1", model="codex-model")
        # A clip made with no AI editor waits on no editor: never counted or moved.
        unedited = self.submit(source="third", editorial_runtime="codex-v1", model="as-picked")
        with self.assertRaises(ValueError):
            self.queue.move_waiting_runs("codex", "codex", "codex-v1", "codex-model")

        self.assertEqual(self.queue.account_statuses()["codex"]["waiting_runs"], 2)
        result = self.queue.move_waiting_runs("codex", "other", "other-v1", "other-model")
        self.assertEqual(result, {"moved": 2, "provider": "other"})
        waiting_counts = {
            name: row["waiting_runs"] for name, row in self.queue.account_statuses().items()
        }
        self.assertEqual((waiting_counts["codex"], waiting_counts["other"]), (0, 2))
        for run_id in (waiting["id"], queued["id"]):
            run = self.queue.get_run(run_id)
            assert run is not None
            self.assertEqual(run["editorial_provider"], "other")
            self.assertEqual(run["state"], "queued")
        kept = self.queue.get_run(unedited["id"])
        assert kept is not None
        self.assertEqual(
            (kept["editorial_provider"], kept["snapshot"]["model"]), ("codex", "as-picked")
        )
        self.queue.cancel(unedited["id"])
        for run_id in (waiting["id"], queued["id"]):
            run = self.queue.get_run(run_id)
            assert run is not None
            self.assertEqual(
                (run["snapshot"]["editorial_runtime"], run["snapshot"]["model"]),
                ("other-v1", "other-model"),
            )
        moved = self.claim()
        self.assertIn(moved["run_id"], {waiting["id"], queued["id"]})
        self.queue.reserve_invocation(moved["id"], moved["lease_token"], "other-work")
        # A run whose editor has a request in flight stays with that editor.
        self.assertEqual(
            self.queue.move_waiting_runs("other", "codex", "codex-v1", "codex-model")["moved"], 1
        )

    def test_provider_waits_and_resume_are_independent(self) -> None:
        self.queue = JobQueue(self.db, runtime_provider=TEST_PROVIDERS.__getitem__)
        self.queue.register_accounts(["codex", "other"])
        self.assertEqual(self.queue.resume_account("other")["provider"], "other")
        first = self.submit(editorial_runtime="codex-v1")
        first_job = self.prepare()
        self.queue.reserve_invocation(first_job["id"], first_job["lease_token"], "codex-work")
        self.queue.fail(first_job["id"], first_job["lease_token"], "waiting_quota", {})

        second = self.submit(editorial_runtime="other-v1")
        second_job = self.prepare()
        self.assertEqual(second_job["run_id"], second["id"])
        reservation = self.queue.reserve_invocation(
            second_job["id"], second_job["lease_token"], "other-work"
        )
        self.assertEqual(self.queue.account_statuses()["other"]["active_invocations"], 1)
        with self.assertRaises(ValueError):
            self.queue.resume_account("other")
        self.queue.resume_account("codex")
        self.assertEqual(self.claim()["run_id"], first["id"])

        self.expire(second_job)
        self.assertIsNone(self.queue.claim("recover"))
        accounts = self.queue.account_statuses()
        self.assertEqual(accounts["codex"]["state"], "ready")
        self.assertEqual(accounts["other"]["state"], "blocked")
        self.assertEqual(
            self.queue.reconcile_invocation(reservation, "failed")["provider"], "other"
        )

    def test_parallel_provider_calls_share_the_source_budget(self) -> None:
        self.queue = JobQueue(
            self.db,
            QueuePolicy(max_invocations_per_source=1),
            runtime_provider=TEST_PROVIDERS.__getitem__,
        )
        self.submit(editorial_runtime="codex-v1")
        first = self.prepare()
        self.queue.reserve_invocation(first["id"], first["lease_token"], "codex-work")
        self.submit(editorial_runtime="other-v1")
        second = self.prepare()
        self.assertEqual(second["editorial_provider"], "other")
        with self.assertRaisesRegex(RuntimeError, "budget"):
            self.queue.reserve_invocation(second["id"], second["lease_token"], "other-work")

    def test_credential_mode_switch_is_fenced_by_active_calls(self) -> None:
        self.submit()
        job = self.prepare()
        with self.assertRaises(ValueError):
            self.queue.switch_credential_mode("codex", "dedicated")
        self.queue.reserve_invocation(job["id"], job["lease_token"], "private-workspace")
        with self.assertRaises(ValueError):
            self.queue.switch_credential_mode("codex", "dedicated")
        self.queue.fail(job["id"], job["lease_token"], "waiting_quota", {})
        self.queue.switch_credential_mode("codex", "dedicated")
        status = self.queue.account_status()
        self.assertEqual(status["credential_mode"], "dedicated")
        self.assertEqual(status["state"], "waiting_quota")

    def test_provider_migration_preserves_legacy_account_and_invocation(self) -> None:
        with patch("clip_factory.infrastructure.database.MIGRATIONS", MIGRATIONS[:22]):
            legacy = IsolatedSchema("legacy_account_test")
        self.addCleanup(legacy.close)
        with legacy.db.connection() as connection:
            connection.execute(
                "UPDATE account_state SET state='blocked',reason='ambiguous_invocation'"
            )
            connection.execute("INSERT INTO streams(stream_key) VALUES('legacy-stream')")
            connection.execute(
                "INSERT INTO runs(id,idempotency_key,source_id,source_metadata,snapshot,stream_key) "
                "VALUES('legacy-run','legacy-key','legacy-source','{}','{}','legacy-stream')"
            )
            connection.execute(
                "INSERT INTO jobs(run_id,stage,revision) VALUES('legacy-run','select',0)"
            )
            connection.execute(
                "INSERT INTO invocations(source_id,job_id,lease_token,workspace,state) "
                "SELECT 'legacy-source',id,'legacy-token','legacy-work','ambiguous' FROM jobs"
            )

        legacy.db.migrate()
        queue = JobQueue(legacy.db)
        status = queue.account_status()
        self.assertEqual(
            (status["id"], status["state"], status["active_invocations"]), (1, "blocked", 1)
        )
        run = queue.get_run("legacy-run")
        assert run is not None
        self.assertEqual(run["editorial_provider"], "codex")
        self.assertEqual(queue.reconcile_invocation(1, "failed")["provider"], "codex")

    def test_revision_review_fencing_and_rerender_budget(self) -> None:
        run = self.submit()
        job = self.prepare()
        self.queue.complete(
            job["id"], job["lease_token"], {"decision": {"disposition": "keep"}}, [], "render"
        )
        render_result = {"clip_artifact_id": CLIP_ARTIFACT["id"], "decision": {}, "technical": {}}
        job = self.claim()
        self.queue.complete(job["id"], job["lease_token"], render_result, [CLIP_ARTIFACT], "assess")
        reviews = ClipReviews(self.db)
        clip = reviews.get_clip(run["id"])
        assert clip is not None
        previous_revision = clip["current_revision_id"]
        job = self.claim()
        self.assertTrue(self.queue.reserve_rerender(job["id"], job["lease_token"]))
        self.assertFalse(self.queue.reserve_rerender(job["id"], job["lease_token"]))
        self.queue.complete(job["id"], job["lease_token"], {"assessment": {}}, [], "render")
        job = self.claim()
        self.assertEqual(job["revision"], 1)
        self.queue.complete(job["id"], job["lease_token"], render_result, [CLIP_ARTIFACT], "assess")
        job = self.claim()
        self.queue.complete(
            job["id"],
            job["lease_token"],
            {"assessment": {}, "disposition": "ready_for_review"},
            [],
            None,
        )
        with self.assertRaises(ValueError):
            reviews.review(run["id"], previous_revision, "approve")
        current = reviews.get_clip(run["id"])
        assert current is not None
        reviews.review(run["id"], current["current_revision_id"], "approve")
        approved = reviews.get_clip(run["id"])
        assert approved is not None
        self.assertEqual(approved["approved_revision_id"], current["current_revision_id"])
        self.assertEqual(len(approved["revisions"]), 2)
        self.assertEqual(len(self.queue.list_artifacts(run["id"])), 2)
        self.assertIsNone(self.queue.get_artifact("../outside"))

    def test_bounded_admission_and_age_expiry(self) -> None:
        self.queue = JobQueue(self.db, QueuePolicy(max_backlog=1))
        run = self.submit()
        with self.assertRaises(ValueError):
            self.submit(source="other")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE runs SET created_at=now()-interval '2 days' WHERE id=%s", (run["id"],)
            )
        self.assertIsNone(self.queue.claim("worker"))
        expired = self.queue.get_run(run["id"])
        assert expired is not None
        self.assertEqual(expired["state"], "expired")

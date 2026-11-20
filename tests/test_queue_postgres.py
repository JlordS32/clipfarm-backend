import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.features.clips import ClipReviews
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.infrastructure.database import Database

TEST_DSN_ENV = "CLIPFARM_TEST_DATABASE_URL"
SOURCE_ARTIFACT = {"id": "a" * 64, "size_bytes": 10, "kind": "source"}
CLIP_ARTIFACT = {"id": "b" * 64, "size_bytes": 20, "kind": "clip"}


@unittest.skipUnless(os.environ.get(TEST_DSN_ENV), "Requires an explicit disposable PostgreSQL DSN")
class PostgresQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dsn = os.environ[TEST_DSN_ENV]
        cls.schema = "queue_test_" + uuid4().hex
        with psycopg.connect(cls.dsn) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.db = Database(make_conninfo(cls.dsn, options=f"-csearch_path={cls.schema}"))
        cls.db.migrate()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        with psycopg.connect(cls.dsn) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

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

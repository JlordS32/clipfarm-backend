import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.clips import ClipReviews
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.storage import (
    FilesystemArtifactStore,
    RetentionPolicy,
    cleanup_artifacts,
)
from clip_factory.infrastructure.database import Database

TEST_DSN_ENV = "CLIPFARM_TEST_DATABASE_URL"
OWNER_TOKEN = "acceptance-owner-token-" * 2
ACCOUNT_WAIT_STATES = ("waiting_quota", "auth_required", "blocked")
EXHAUSTED_SOURCE_ATTEMPTS = 3
EXTENDED_STAGE_ATTEMPTS = 5
STORE_LIMIT_BYTES = 1_000_000


@unittest.skipUnless(os.getenv(TEST_DSN_ENV), "Requires disposable PostgreSQL")
class PostgresAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base_dsn = os.environ[TEST_DSN_ENV]
        cls.schema = "acceptance_test_" + uuid4().hex
        with psycopg.connect(cls.base_dsn) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.dsn = make_conninfo(cls.base_dsn, options=f"-csearch_path={cls.schema}")
        cls.db = Database(cls.dsn)
        cls.db.migrate()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        with psycopg.connect(cls.base_dsn) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute("TRUNCATE streams,artifacts,account_state RESTART IDENTITY CASCADE")
            connection.execute("INSERT INTO account_state(id) VALUES(1)")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.store = FilesystemArtifactStore(self.directory / "store", STORE_LIMIT_BYTES)
        self.queue = JobQueue(self.db)
        self.reviews = ClipReviews(self.db)

    def artifact(self, payload: bytes, kind: str) -> dict[str, Any]:
        path = self.directory / uuid4().hex
        path.write_bytes(payload)
        artifact_id = self.store.put_file(path)
        return {"id": artifact_id, "size_bytes": len(payload), "kind": kind}

    def submit(self, source: str, revision: int = 0) -> dict[str, Any]:
        artifact = self.artifact(source.encode(), "source")
        return self.queue.submit(
            source,
            {
                "media_artifact_id": artifact["id"],
                "credit": {"creator": source},
                "artifacts": [artifact],
            },
            {"version": revision},
            source,
            str(uuid4()),
        )

    def claim(self, stage: str) -> dict[str, Any]:
        job = self.queue.claim("acceptance-worker")
        assert job is not None
        self.assertEqual(job["stage"], stage)
        return job

    def complete(self, job: dict[str, Any], next_stage: str | None) -> None:
        self.assertTrue(self.queue.complete(job["id"], job["lease_token"], {}, [], next_stage))

    def ready_render(self, source: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self.submit(source)
        self.complete(self.claim("prepare"), "select")
        self.complete(self.claim("select"), "render")
        return run, self.claim("render")

    def render_result(self, artifact: dict[str, Any]) -> dict[str, Any]:
        return {"clip_artifact_id": artifact["id"], "decision": {}, "technical": {"decode": True}}

    def test_approved_revision_and_its_source_survive_retention_while_control_expires(self) -> None:
        approved, job = self.ready_render("approved-source")
        approved_output = self.artifact(b"approved output", "clip")
        self.assertTrue(
            self.queue.complete(
                job["id"],
                job["lease_token"],
                self.render_result(approved_output),
                [approved_output],
                None,
            )
        )
        clip = self.reviews.get_clip(approved["id"])
        assert clip is not None
        approved_revision = clip["current_revision_id"]
        self.reviews.review(approved["id"], approved_revision, "approve")

        control, job = self.ready_render("unapproved-source")
        control_output = self.artifact(b"unapproved output", "clip")
        self.assertTrue(
            self.queue.complete(
                job["id"],
                job["lease_token"],
                self.render_result(control_output),
                [control_output],
                None,
            )
        )
        with self.db.connection() as connection:
            connection.execute("UPDATE runs SET updated_at=now()-interval '8 days'")
        for artifact in self.queue.list_artifacts():
            os.utime(self.store.path_for(artifact["id"]), (0, 0))

        policy = RetentionPolicy(completed_seconds=1, orphan_seconds=0)
        preview = cleanup_artifacts(self.db, self.store, policy=policy)
        self.assertEqual(preview["expired_runs"], [control["id"]])
        removed = cleanup_artifacts(self.db, self.store, apply=True, policy=policy)
        self.assertIn(control_output["id"], removed["artifacts"])
        self.assertFalse(self.store.path_for(control_output["id"]).exists())
        self.assertIsNone(self.queue.get_artifact(control_output["id"]))
        self.assertEqual(
            self.store.path_for(approved_output["id"]).read_bytes(), b"approved output"
        )
        self.assertEqual(
            self.store.path_for(approved["source_metadata"]["media_artifact_id"]).read_bytes(),
            b"approved-source",
        )
        preserved = self.reviews.get_clip(approved["id"])
        assert preserved is not None
        self.assertEqual(preserved["approved_revision_id"], approved_revision)
        self.assertEqual(preserved["current_revision_id"], approved_revision)
        self.assertEqual(preserved["state"], "succeeded")
        self.assertEqual(len(self.queue.list_artifacts(approved["id"])), 2)

    def test_account_wait_states_preserve_media_capacity_and_remain_visible_through_api(
        self,
    ) -> None:
        settings = ServiceSettings(
            database_url=self.dsn,
            artifact_root=self.store.root,
            work_root=self.directory / "work",
            api_token=OWNER_TOKEN,
        )
        with TestClient(create_app(settings, self.db)) as client:
            for state in ACCOUNT_WAIT_STATES:
                with self.subTest(state=state):
                    render_run, held_render = self.ready_render(state + "-render")
                    model_run = self.submit(state + "-model")
                    self.complete(self.claim("prepare"), "select")
                    prepare_run = self.submit(state + "-prepare")
                    self.queue.fail(
                        held_render["id"], held_render["lease_token"], "retry", {}, retry_seconds=0
                    )
                    self.queue.set_account_state(state, "acceptance wait")

                    response = client.get(
                        "/v1/agent/status", headers={"Authorization": "Bearer " + OWNER_TOKEN}
                    )
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()["state"], state)
                    claims = [self.queue.claim("media-one"), self.queue.claim("media-two")]
                    self.assertEqual({job["stage"] for job in claims if job}, {"prepare", "render"})
                    self.assertEqual(
                        {job["run_id"] for job in claims if job},
                        {prepare_run["id"], render_run["id"]},
                    )
                    self.assertIsNone(self.queue.claim("editorial-must-wait"))
                    pending = self.queue.get_run(model_run["id"])
                    assert pending is not None
                    self.assertEqual(pending["jobs"][-1]["status"], "queued")
                    for run in (render_run, prepare_run, model_run):
                        self.queue.cancel(run["id"])
                    self.queue.resume_account()

    def test_cancelled_render_cannot_publish_artifacts_or_revision(self) -> None:
        run, cancelled_job = self.ready_render("cancelled-source")
        output = self.artifact(b"late cancelled output", "clip")
        self.queue.cancel(run["id"])
        self.assertFalse(
            self.queue.complete(
                cancelled_job["id"],
                cancelled_job["lease_token"],
                self.render_result(output),
                [output],
                None,
            )
        )
        current = self.queue.get_run(run["id"])
        assert current is not None
        self.assertEqual(current["state"], "cancelled")
        self.assertIsNone(current["current_revision_id"])
        self.assertNotIn("clip_artifact_id", current["context"])
        self.assertIsNone(self.queue.get_artifact(output["id"]))
        self.assertIsNone(self.reviews.get_clip(run["id"]))

    def test_reclaimed_render_has_one_winning_revision_and_rejects_late_artifact(self) -> None:
        run, stale_job = self.ready_render("reclaimed-source")
        stale_output = self.artifact(b"stale output", "clip")
        winner_output = self.artifact(b"winning output", "clip")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
                (stale_job["id"],),
            )
        winner = self.claim("render")
        self.assertFalse(
            self.queue.complete(
                stale_job["id"],
                stale_job["lease_token"],
                self.render_result(stale_output),
                [stale_output],
                None,
            )
        )
        self.assertTrue(
            self.queue.complete(
                winner["id"],
                winner["lease_token"],
                self.render_result(winner_output),
                [winner_output],
                None,
            )
        )
        self.assertFalse(
            self.queue.complete(
                winner["id"],
                winner["lease_token"],
                self.render_result(winner_output),
                [winner_output],
                None,
            )
        )
        clip = self.reviews.get_clip(run["id"])
        assert clip is not None
        self.assertEqual(len(clip["revisions"]), 1)
        self.assertEqual(clip["revisions"][0]["artifact_id"], winner_output["id"])
        self.assertIsNone(self.queue.get_artifact(stale_output["id"]))

    def test_manual_retries_preserve_source_call_budget_across_reanalysis(self) -> None:
        self.queue = JobQueue(self.db, QueuePolicy(max_attempts=EXTENDED_STAGE_ATTEMPTS))
        run = self.submit("retry-source")
        original_metadata = run["source_metadata"]
        self.complete(self.claim("prepare"), "select")
        for attempt in range(EXHAUSTED_SOURCE_ATTEMPTS):
            job = self.claim("select")
            self.assertEqual(job["attempts"], attempt + 1)
            self.queue.reserve_invocation(job["id"], job["lease_token"], "private-test-workspace")
            self.queue.fail(job["id"], job["lease_token"], "failed", {"reason": "known failure"})
            self.queue.retry(run["id"])
        job = self.claim("select")
        with self.assertRaisesRegex(RuntimeError, "budget"):
            self.queue.reserve_invocation(job["id"], job["lease_token"], "private-test-workspace")
        self.queue.fail(job["id"], job["lease_token"], "blocked", {"reason": "budget exhausted"})
        current = self.queue.get_run(run["id"])
        assert current is not None
        self.assertEqual(current["source_metadata"], original_metadata)
        self.assertEqual(len(current["invocations"]), EXHAUSTED_SOURCE_ATTEMPTS)

        reanalysis = self.submit("retry-source", revision=1)
        self.assertNotEqual(reanalysis["id"], run["id"])
        self.complete(self.claim("prepare"), "select")
        job = self.claim("select")
        with self.assertRaisesRegex(RuntimeError, "budget"):
            self.queue.reserve_invocation(job["id"], job["lease_token"], "another-workspace")
        self.assertEqual(
            self.store.path_for(original_metadata["media_artifact_id"]).read_bytes(),
            b"retry-source",
        )

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.app.settings import ServiceSettings
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.infrastructure.database import Database


class ResourcePolicyTests(unittest.TestCase):
    def test_invalid_capacity_is_rejected_and_environment_wires_one_policy(self) -> None:
        for value in (0, -1, True, 1.5, 65):
            with self.subTest(value=value), self.assertRaises(ValueError):
                QueuePolicy(max_running_media=value)
        with patch.dict(
            os.environ,
            {
                "CLIPFARM_DATABASE_URL": "unused",
                "CLIPFARM_MAX_RUNNING_PREPARE": "3",
                "CLIPFARM_MAX_RUNNING_RENDER": "4",
                "CLIPFARM_MAX_RUNNING_MEDIA": "5",
            },
        ):
            policy = ServiceSettings.from_env().queue_policy()
        self.assertEqual(
            (policy.max_running_prepare, policy.max_running_render, policy.max_running_media),
            (3, 4, 5),
        )


@unittest.skipUnless(os.getenv("CLIPFARM_TEST_DATABASE_URL"), "Dedicated PostgreSQL required")
class ResourceAdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = os.environ["CLIPFARM_TEST_DATABASE_URL"]
        cls.schema = "resource_test_" + uuid4().hex
        with psycopg.connect(cls.base) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.db = Database(make_conninfo(cls.base, options=f"-csearch_path={cls.schema}"))
        cls.db.migrate()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        with psycopg.connect(cls.base) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute("TRUNCATE streams,account_state RESTART IDENTITY CASCADE")
            connection.execute("INSERT INTO account_state(id) VALUES(1)")
        self.queue = JobQueue(self.db)

    def submit(self, name: str) -> dict:
        return self.queue.submit(name, {}, {}, name, str(uuid4()))

    def test_concurrent_workers_cannot_exceed_prepare_capacity(self) -> None:
        for index in range(4):
            self.submit(f"source-{index}")
        with ThreadPoolExecutor(max_workers=4) as workers:
            claims = list(workers.map(self.queue.claim, (f"worker-{i}" for i in range(4))))
        self.assertEqual(sum(claim is not None for claim in claims), 1)

    def test_cancel_and_expired_lease_release_capacity(self) -> None:
        run = self.submit("first")
        self.submit("second")
        old = self.queue.claim("first")
        assert old is not None
        self.assertIsNone(self.queue.claim("blocked"))
        self.queue.cancel(run["id"])
        active = self.queue.claim("replacement")
        assert active is not None
        self.submit("third")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
                (active["id"],),
            )
        fresh = self.queue.claim("recovery")
        self.assertIsNotNone(fresh)
        self.assertFalse(self.queue.complete(active["id"], active["lease_token"], {}, [], None))

    def test_combined_capacity_and_model_slots_are_separate(self) -> None:
        self.submit("render-source")
        prepare = self.queue.claim("prepare")
        assert prepare is not None
        self.queue.complete(prepare["id"], prepare["lease_token"], {}, [], "select")
        selection = self.queue.claim("select")
        assert selection is not None
        self.queue.complete(selection["id"], selection["lease_token"], {}, [], "render")
        render = self.queue.claim("render")
        assert render is not None
        self.submit("next-source")
        prepare = self.queue.claim("prepare-next")
        assert prepare is not None
        self.queue.complete(prepare["id"], prepare["lease_token"], {}, [], "select")
        model = self.queue.claim("model-next")
        assert model is not None
        self.assertEqual(model["stage"], "select")
        self.submit("third-source")
        prepare = self.queue.claim("third")
        assert prepare is not None
        self.submit("fourth-source")
        self.assertIsNone(self.queue.claim("full"))
        with self.db.connection() as connection:
            connection.execute("UPDATE account_state SET state='waiting_quota' WHERE id=1")
        self.queue.cancel(prepare["run_id"])
        self.assertIsNotNone(self.queue.claim("media-during-quota"))

    def test_configured_capacity_can_exceed_three_and_combined_limit_still_applies(self) -> None:
        self.queue = JobQueue(
            self.db, QueuePolicy(max_running_prepare=8, max_running_render=8, max_running_media=8)
        )
        for index in range(9):
            self.submit(f"source-{index}")
        with ThreadPoolExecutor(max_workers=9) as workers:
            claims = list(workers.map(self.queue.claim, (f"worker-{i}" for i in range(9))))
        self.assertEqual(sum(claim is not None for claim in claims), 8)

    def test_combined_limit_applies_below_individual_stage_limits(self) -> None:
        self.queue = JobQueue(
            self.db, QueuePolicy(max_running_prepare=8, max_running_render=8, max_running_media=2)
        )
        for index in range(3):
            self.submit(f"source-{index}")
        self.assertIsNotNone(self.queue.claim("first"))
        self.assertIsNotNone(self.queue.claim("second"))
        self.assertIsNone(self.queue.claim("combined-full"))

    def test_render_limit_does_not_block_eligible_preparation(self) -> None:
        for index in range(2):
            self.submit(f"render-{index}")
            prepare = self.queue.claim(f"prepare-{index}")
            assert prepare is not None
            self.queue.complete(prepare["id"], prepare["lease_token"], {}, [], "select")
            selection = self.queue.claim(f"select-{index}")
            assert selection is not None
            self.queue.complete(selection["id"], selection["lease_token"], {}, [], "render")
            if index == 0:
                render = self.queue.claim("render-first")
                assert render is not None
        self.assertIsNone(self.queue.claim("render-full"))
        self.submit("prepare-eligible")
        next_job = self.queue.claim("prepare-despite-render-limit")
        assert next_job is not None
        self.assertEqual(next_job["stage"], "prepare")

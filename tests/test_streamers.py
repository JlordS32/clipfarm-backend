import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.features.streamers import (
    Observation,
    ObserverPolicy,
    OwnershipLost,
    Streamers,
    WatchConfig,
    validate_capture_lease,
)
from clip_factory.infrastructure.database import Database


class WatchContractTests(unittest.TestCase):
    def test_canonical_channels_and_public_evidence_are_bounded(self) -> None:
        for channel in ("https://example.com", "../private", "name", "@../private"):
            with self.subTest(channel=channel), self.assertRaises(ValueError):
                WatchConfig(provider="youtube", channel_id=channel, creator="Owner", model="model")
        with self.assertRaises(ValueError):
            Observation(state="live")
        with self.assertRaises(ValueError):
            Observation(state="unknown", original_url="https://user:secret@youtube.com/watch?v=x")
        with self.assertRaises(ValueError):
            ObserverPolicy(recorder_capacity=0)
        with self.assertRaises(ValueError):
            WatchConfig(
                provider="youtube", channel_id="@name", creator="Owner", model="../../invalid"
            )
        self.assertEqual(
            WatchConfig(
                provider="youtube", channel_id="@MixedCase", creator="Owner", model="model"
            ).channel_id,
            "@mixedcase",
        )
        for url in (
            "https://www.youtube.com/watch?v=video&token=private",
            "https://www.youtube.com/api/private",
            "https://www.twitch.tv/channel?token=private",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                Observation(state="unknown", original_url=url)


@unittest.skipUnless(os.getenv("CLIPFARM_TEST_DATABASE_URL"), "Dedicated PostgreSQL required")
class StreamerStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base = os.environ["CLIPFARM_TEST_DATABASE_URL"]
        cls.schema = "streamer_test_" + uuid4().hex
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
            connection.execute("TRUNCATE watched_channels,observer_leadership CASCADE")
            connection.execute("INSERT INTO observer_leadership(id) VALUES(1)")
        self.streamers = Streamers(self.db)
        self.owner = "observer"
        self.token = self.streamers.acquire_leadership(self.owner)
        assert self.token is not None

    def watch(self, name: str = "streamer", **changes):
        return self.streamers.upsert_watch(
            WatchConfig(
                provider="youtube",
                channel_id="@" + name,
                creator=name,
                model="test-model",
                **changes,
            )
        )

    def observe(self, watch, state="live", broadcast="broadcast", **changes):
        observation = Observation(
            state=state,
            broadcast_id=broadcast if state == "live" else None,
            original_url=f"https://www.youtube.com/watch?v={broadcast}"
            if state == "live"
            else None,
            **changes,
        )
        return self.streamers.record_observation(watch["id"], observation, self.owner, self.token)

    def expire(self, table, predicate="true"):
        with self.db.connection() as connection:
            connection.execute(
                sql.SQL(
                    "UPDATE {} SET lease_until=clock_timestamp()-interval '1 second' WHERE "
                    + predicate
                ).format(sql.Identifier(table))
            )

    def test_already_live_start_and_repeated_observations_are_idempotent(self) -> None:
        watch = self.watch()
        self.assertEqual(self.streamers.due_watches(self.owner, self.token)[0][0], watch["id"])
        self.observe(watch)
        self.assertEqual(self.streamers.due_watches(self.owner, self.token), [])
        first = self.streamers.reconcile()
        self.observe(watch)
        second = self.streamers.reconcile()
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["id"], second[0]["id"])
        assigned = self.streamers.claim_session("node")
        self.assertIsNotNone(assigned)
        self.assertEqual(assigned["epoch"], 0)
        self.assertIsNone(self.streamers.claim_session("second-node"))

    def test_provider_failure_is_unknown_and_stale_state_eventually_drains(self) -> None:
        watch = self.watch()
        self.observe(watch)
        self.streamers.reconcile()
        assigned = self.streamers.claim_session("node")
        self.observe(watch, state="unknown", reason="provider_unavailable")
        current = self.streamers.list_watches()[0]
        self.assertEqual(current["observed_state"], "unknown")
        self.assertTrue(current["capture_intent"])
        self.assertIsNotNone(current["last_success_at"])
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE watched_channels SET last_success_at=clock_timestamp()-interval '1 hour'"
            )
        self.streamers.reconcile()
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "draining")
        self.assertTrue(self.streamers.list_watches()[0]["stale"])
        self.assertFalse(self.streamers.list_watches()[0]["capture_intent"])

    def test_offline_confirmation_and_category_grace_preserve_running_capture(self) -> None:
        watch = self.watch(allowed_categories=("GTA",))
        self.observe(watch, category="GTA")
        self.streamers.reconcile()
        assigned = self.streamers.claim_session("node")
        self.observe(watch, state="offline")
        self.streamers.reconcile()
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "recording")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE watched_channels SET transition_since=clock_timestamp()-interval '1 hour'"
            )
        self.observe(watch, state="offline")
        self.streamers.reconcile()
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "draining")

    def test_category_change_requires_grace_and_unknown_chat_is_not_quiet(self) -> None:
        watch = self.watch(allowed_categories=("GTA",))
        self.observe(watch, category="GTA", chat_state="unavailable")
        self.streamers.reconcile()
        assigned = self.streamers.claim_session("node")
        self.observe(watch, category="Other")
        self.streamers.reconcile()
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "recording")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE watched_channels SET transition_since=clock_timestamp()-interval '1 hour'"
            )
        self.observe(watch, category="Other")
        self.streamers.reconcile()
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "draining")

    def test_observer_leadership_loss_fences_updates_and_can_recover(self) -> None:
        watch = self.watch()
        self.assertIsNone(self.streamers.acquire_leadership("other"))
        self.expire("observer_leadership")
        fresh = self.streamers.acquire_leadership("replacement")
        self.assertIsNotNone(fresh)
        self.assertFalse(self.streamers.renew_leadership(self.owner, self.token))
        with self.assertRaises(OwnershipLost):
            self.observe(watch)
        self.assertTrue(
            self.streamers.record_observation(
                watch["id"], Observation(state="offline"), "replacement", fresh
            )
        )

    def test_expired_recorder_reclaims_epoch_and_stale_tokens_cannot_append(self) -> None:
        watch = self.watch()
        self.observe(watch)
        self.streamers.reconcile()
        old = self.streamers.claim_session("first")
        self.expire("capture_sessions")
        fresh = self.streamers.claim_session("replacement")
        self.assertEqual(fresh["id"], old["id"])
        self.assertEqual(fresh["epoch"], old["epoch"] + 1)
        self.assertFalse(self.streamers.heartbeat_session(old["id"], "first", old["lease_token"]))
        self.assertFalse(self.streamers.close_session(old["id"], "first", old["lease_token"]))
        with self.db.connection() as connection:
            self.assertFalse(validate_capture_lease(connection, old["id"], old["lease_token"]))
            self.assertTrue(validate_capture_lease(connection, fresh["id"], fresh["lease_token"]))
        self.assertEqual(self.streamers.next_epoch(fresh["id"], fresh["lease_token"]), 2)
        self.assertFalse(
            self.streamers.record_session_status(old["id"], old["lease_token"], "reconnecting")
        )
        self.assertTrue(
            self.streamers.record_session_status(fresh["id"], fresh["lease_token"], "reconnecting")
        )
        self.assertEqual(self.streamers.get_session(fresh["id"])["reason"], "reconnecting")
        self.assertEqual(self.streamers.get_watch(watch["id"])["id"], watch["id"])
        with self.assertRaises(ValueError):
            self.streamers.record_session_status(
                fresh["id"], fresh["lease_token"], "https://private"
            )

    def test_capacity_is_bounded_fair_and_can_exceed_three(self) -> None:
        self.streamers = Streamers(self.db, ObserverPolicy(recorder_capacity=4, node_capacity=4))
        for index in range(6):
            self.observe(self.watch("watch" + str(index)), broadcast="broadcast" + str(index))
        self.streamers.reconcile()
        with ThreadPoolExecutor(max_workers=6) as workers:
            claims = list(workers.map(self.streamers.claim_session, ["node"] * 6))
        self.assertEqual(sum(claim is not None for claim in claims), 4)
        pending = [row for row in self.streamers.list_sessions() if row["state"] == "pending"]
        self.assertEqual(len(pending), 2)
        claimed = next(row for row in claims if row is not None)
        self.assertTrue(self.streamers.close_session(claimed["id"], "node", claimed["lease_token"]))
        self.assertIsNotNone(self.streamers.claim_session("node"))

    def test_disabling_capture_drains_and_candidate_pause_is_separate(self) -> None:
        watch = self.watch()
        self.observe(watch)
        self.streamers.reconcile()
        assigned = self.streamers.claim_session("node")
        self.assertTrue(self.streamers.set_enabled(watch["id"], False, candidates_only=True))
        self.streamers.reconcile()
        row = self.streamers.get_session(assigned["id"])
        self.assertEqual(row["state"], "recording")
        self.assertFalse(row["candidate_enabled"])
        self.assertTrue(self.streamers.set_enabled(watch["id"], False))
        self.streamers.reconcile()
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "draining")

    def test_changed_broadcast_waits_for_previous_drain_and_no_session_reopens(self) -> None:
        watch = self.watch()
        self.observe(watch)
        self.streamers.reconcile()
        old = self.streamers.claim_session("node")
        self.observe(watch, broadcast="replacement")
        self.streamers.reconcile()
        self.assertIsNone(self.streamers.claim_session("node"))
        self.streamers.close_session(old["id"], "node", old["lease_token"])
        fresh = self.streamers.claim_session("node")
        self.assertNotEqual(old["id"], fresh["id"])
        self.streamers.close_session(fresh["id"], "node", fresh["lease_token"])
        self.streamers.reconcile()
        self.assertIsNone(self.streamers.claim_session("node"))

    def test_pending_intent_expires_and_configured_watch_count_is_bounded(self) -> None:
        self.streamers = Streamers(self.db, ObserverPolicy(max_watches=1))
        watch = self.watch()
        self.observe(watch)
        self.streamers.reconcile()
        with self.assertRaises(ValueError):
            self.watch("second")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE watched_channels SET last_success_at=clock_timestamp()-interval '1 hour'"
            )
        self.assertIsNone(self.streamers.claim_session("node"))
        self.streamers.reconcile()
        self.assertEqual(self.streamers.list_sessions()[0]["state"], "ended")

    def test_stopped_policy_can_resume_same_broadcast_with_new_epoch(self) -> None:
        watch = self.watch()
        self.observe(watch)
        self.streamers.reconcile()
        old = self.streamers.claim_session("node")
        self.streamers.set_enabled(watch["id"], False)
        self.streamers.reconcile()
        self.streamers.close_session(old["id"], "node", old["lease_token"], "capture_policy_stop")
        self.streamers.set_enabled(watch["id"], True)
        self.observe(watch)
        self.streamers.reconcile()
        fresh = self.streamers.claim_session("node")
        self.assertEqual(old["id"], fresh["id"])
        self.assertEqual(fresh["epoch"], 1)

    def test_ineligible_new_broadcast_does_not_inherit_old_capture_grace(self) -> None:
        watch = self.watch(allowed_categories=("GTA",))
        self.observe(watch, category="GTA")
        self.streamers.reconcile()
        assigned = self.streamers.claim_session("node")
        self.observe(watch, broadcast="unrelated", category="Other")
        self.streamers.reconcile()
        self.assertEqual(len(self.streamers.list_sessions()), 1)
        self.assertEqual(self.streamers.get_session(assigned["id"])["state"], "recording")
        self.assertEqual(self.streamers.list_watches()[0]["broadcast_id"], "broadcast")

    def test_unknown_lookup_uses_bounded_backoff_without_success_timestamp(self) -> None:
        watch = self.watch()
        for _ in range(12):
            self.observe(watch, state="unknown")
        current = self.streamers.list_watches()[0]
        self.assertIsNone(current["last_success_at"])
        self.assertFalse(current["capture_intent"])
        self.assertEqual((current["next_check_at"] - current["observed_at"]).total_seconds(), 900)

    def test_alias_watches_cannot_duplicate_same_provider_broadcast(self) -> None:
        first = self.watch("alias")
        second = self.streamers.upsert_watch(
            WatchConfig(
                provider="youtube",
                channel_id="UCabcdefghijklmnopqrstuv",
                creator="alias",
                model="test-model",
            )
        )
        self.observe(first)
        self.observe(second)
        with ThreadPoolExecutor(max_workers=2) as workers:
            list(workers.map(lambda _: self.streamers.reconcile(), range(2)))
        self.assertEqual(len(self.streamers.list_sessions()), 1)
        self.assertEqual(
            sum(
                watch["intent_reason"] == "broadcast_owned_by_alias"
                for watch in self.streamers.list_watches()
            ),
            1,
        )
        self.assertIsNotNone(self.streamers.claim_session("node"))
        self.assertIsNone(self.streamers.claim_session("other"))

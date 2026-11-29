import unittest
from datetime import UTC, datetime, timedelta

from pydantic import ValidationError
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.features.automations import (
    Actions,
    Automations,
    AutomationStore,
    Conditions,
    RuleInput,
    capture_gate,
    decide,
    matches,
)
from clip_factory.features.streamers import (
    Observation,
    StreamerProfiles,
    Streamers,
    WatchConfig,
)

# A Wednesday, 21:30 in UTC.
NOW = datetime(2026, 11, 25, 21, 30, tzinfo=UTC)


def live(**changes: object) -> Observation:
    return Observation(
        state="live",
        broadcast_id="broadcast",
        original_url="https://www.youtube.com/watch?v=broadcast",
        **changes,
    )


def rule(
    rule_id: str, conditions: Conditions, *, enabled: bool = True, record: bool = True
) -> dict:
    return {
        "id": rule_id,
        "version": 1,
        "name": rule_id,
        "enabled": enabled,
        "conditions": conditions.model_dump(mode="json"),
        "actions": Actions(record=record).model_dump(mode="json"),
    }


class ConditionTests(unittest.TestCase):
    def test_conditions_reject_incomplete_or_unknown_values(self) -> None:
        for changes in (
            {"timezone": "Mars/Olympus"},
            {"start_hour": 9},
            {"start_hour": 9, "end_hour": 9},
            {"days": (7,)},
            {"min_viewers": -1},
            {"title_includes": ("x" * 101,)},
            {"unexpected": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                Conditions.model_validate(changes)
        self.assertEqual(Conditions(title_includes=(" gta ", "gta", "")).title_includes, ("gta",))
        with self.assertRaises(ValidationError):
            RuleInput(name="   ")

    def test_each_condition_must_hold(self) -> None:
        stream = live(
            category="Grand Theft Auto VI",
            title="Heists all night",
            viewers=1200,
            started_at=NOW - timedelta(minutes=40),
        )
        cases = [
            (Conditions(), True),
            (Conditions(platforms=("twitch",)), False),
            (Conditions(categories_include=("grand theft auto vi",)), True),
            (Conditions(categories_include=("Just Chatting",)), False),
            (Conditions(categories_exclude=("Grand Theft Auto VI",)), False),
            (Conditions(title_includes=("HEIST",)), True),
            (Conditions(title_excludes=("night",)), False),
            (Conditions(days=(2,)), True),
            (Conditions(days=(5, 6)), False),
            (Conditions(start_hour=20, end_hour=23), True),
            (Conditions(start_hour=22, end_hour=4), False),
            (Conditions(start_hour=21, end_hour=4), True),
            # 21:30 UTC is 08:30 the next morning in Sydney.
            (Conditions(start_hour=21, end_hour=23, timezone="Australia/Sydney"), False),
            (Conditions(min_viewers=1000), True),
            (Conditions(min_viewers=5000), False),
            (Conditions(min_minutes_live=30), True),
            (Conditions(min_minutes_live=60), False),
        ]
        for conditions, expected in cases:
            with self.subTest(conditions=conditions.model_dump(exclude_defaults=True)):
                self.assertEqual(matches(conditions, "youtube", stream, NOW), expected)

    def test_a_fact_the_platform_did_not_give_never_matches(self) -> None:
        stream = live()
        self.assertFalse(matches(Conditions(min_viewers=0), "youtube", stream, NOW))
        self.assertFalse(matches(Conditions(min_minutes_live=0), "youtube", stream, NOW))
        self.assertFalse(matches(Conditions(categories_include=("Art",)), "youtube", stream, NOW))

    def test_the_first_enabled_match_decides(self) -> None:
        rules = [
            rule("off", Conditions(), enabled=False),
            rule("skip-chat", Conditions(categories_include=("Just Chatting",)), record=False),
            rule("all", Conditions()),
        ]
        chatting = decide(rules, "youtube", live(category="Just Chatting"), NOW)
        self.assertEqual((chatting.record, chatting.reason), (False, "rule_skips_recording"))
        assert chatting.rule is not None
        self.assertEqual(chatting.rule["rule_id"], "skip-chat")
        gaming = decide(rules, "youtube", live(category="Art"), NOW)
        self.assertTrue(gaming.record)
        assert gaming.rule is not None
        self.assertEqual((gaming.rule["rule_id"], gaming.rule["version"]), ("all", 1))
        none = decide(rules[:2], "youtube", live(category="Art"), NOW)
        self.assertEqual((none.record, none.reason, none.rule), (False, "no_rule_matched", None))


@requires_postgres
class AutomatedObservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("automation_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "TRUNCATE watched_channels,observer_leadership,streamer_profiles,"
                "automation_rules CASCADE"
            )
            connection.execute("INSERT INTO observer_leadership(id) VALUES(1)")
        self.streamers = Streamers(self.db)
        self.store = AutomationStore(self.db)
        self.token = self.streamers.acquire_leadership("observer")
        assert self.token is not None
        self.watch = self.streamers.upsert_watch(
            WatchConfig(
                provider="youtube", channel_id="@streamer", creator="Streamer", model="model"
            )
        )
        self.profile_id = self.watch["profile_id"]

    def observe(self, **changes: object) -> dict:
        assert self.token is not None
        self.streamers.record_observation(
            self.watch["id"], live(**changes), "observer", self.token, capture_gate
        )
        watch = self.streamers.get_watch(self.watch["id"])
        assert watch is not None
        return watch

    def test_a_profile_without_automation_keeps_its_watch_setting(self) -> None:
        self.store.create(RuleInput(name="Never", actions=Actions(record=False)))
        self.assertTrue(self.observe()["capture_intent"])

    def test_rules_decide_for_an_automated_profile_and_the_recording_keeps_the_rule(self) -> None:
        self.store.set_profile(self.profile_id, True)
        quiet = self.observe(category="Art")
        self.assertEqual(
            (quiet["capture_intent"], quiet["intent_reason"]), (False, "no_rule_matched")
        )
        gta = Conditions(categories_include=("Grand Theft Auto VI",))
        created = self.store.create(
            RuleInput(name="GTA only", profile_id=self.profile_id, conditions=gta)
        )
        updated = self.store.update(
            created["id"],
            RuleInput(
                name="GTA only",
                profile_id=self.profile_id,
                conditions=gta,
                actions=Actions(clips_per_hour=4),
            ),
        )
        self.assertEqual(updated["version"], 2)
        recorded = self.observe(category="Grand Theft Auto VI")
        self.assertEqual(
            (recorded["capture_intent"], recorded["intent_reason"]), (True, "eligible_live")
        )
        sessions = self.streamers.reconcile()
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["automation"]["rule_id"], created["id"])
        self.assertEqual(sessions[0]["automation"]["version"], 2)
        self.assertEqual(sessions[0]["automation"]["actions"]["clips_per_hour"], 4)

    def test_turning_a_profile_on_and_off_follows_its_watches(self) -> None:
        automations = Automations(self.store, self.streamers, StreamerProfiles(self.db))
        overview = automations.set_profile(self.profile_id, False, "model")
        self.assertEqual(overview["profiles"], {self.profile_id: False})
        watch = self.streamers.get_watch(self.watch["id"])
        assert watch is not None
        self.assertFalse(watch["enabled"])
        automations.set_profile(self.profile_id, True, "model")
        watch = self.streamers.get_watch(self.watch["id"])
        assert watch is not None
        self.assertTrue(watch["enabled"])
        with self.assertRaises(LookupError):
            automations.set_profile("missing", True, "model")

    def test_rules_reorder_only_as_a_whole_and_merge_moves_them(self) -> None:
        first = self.store.create(RuleInput(name="First", profile_id=self.profile_id))
        second = self.store.create(RuleInput(name="Second"))
        with self.assertRaises(ValueError):
            self.store.reorder([first["id"]])
        order = self.store.reorder([second["id"], first["id"]])
        self.assertEqual([row["position"] for row in order if row["id"] == second["id"]], [1])
        self.store.set_profile(self.profile_id, True)
        other = self.streamers.upsert_watch(
            WatchConfig(provider="youtube", channel_id="@other", creator="Other", model="model")
        )
        StreamerProfiles(self.db).merge(self.profile_id, other["profile_id"])
        moved = [row for row in self.store.rules() if row["id"] == first["id"]]
        self.assertEqual(moved[0]["profile_id"], other["profile_id"])
        self.assertEqual(self.store.automated_profiles(), {other["profile_id"]: True})

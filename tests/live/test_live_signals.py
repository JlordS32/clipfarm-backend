import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

from support.postgres import IsolatedSchema

from clip_factory.app.live.chat import ChatIngest
from clip_factory.app.live.moments import chat_for_segment, chat_pending
from clip_factory.app.live.selection import clips_per_hour, rank, select_moments
from clip_factory.features.capture import CapturePolicy, CaptureStore
from clip_factory.features.detection import (
    ChatterWindow,
    LiveChatMessage,
    LiveChatRepository,
    LiveSignalPolicy,
    LiveSignalState,
    RollingMomentDetector,
)
from clip_factory.features.providers import (
    ProviderError,
    TwitchChatTransport,
    YouTubeChatTransport,
    youtube_live_messages,
)
from clip_factory.features.streamers import (
    CaptureSessionLedger,
    Observation,
    Streamers,
    WatchConfig,
    validate_capture_lease,
)

START = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def youtube_line(author: str, text: str, sent: datetime) -> str:
    renderer = {
        "authorExternalChannelId": author,
        "timestampUsec": str(int(sent.timestamp() * 1_000_000)),
        "message": {"runs": [{"text": text}]},
    }
    action = {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": renderer}}}
    return json.dumps({"replayChatItemAction": {"actions": [action]}, "isLive": True})


class FakeSocket:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.sent: list[bytes] = []

    def settimeout(self, value: float) -> None:
        pass

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, size: int) -> bytes:
        return self.chunks.pop(0) if self.chunks else b""

    def close(self) -> None:
        pass


class ChatTests(unittest.TestCase):
    def test_distinct_chatters_count_once_per_window_and_reactions_twice(self) -> None:
        window = ChatterWindow(START)
        for author, text, second in [
            ("a", "hello", 0),
            ("a", "hello again", 1),
            ("b", "LMAO", 1),
            ("c", "join the giveaway", 2),
            ("", "anonymous", 2),
        ]:
            window.add(LiveChatMessage(at(second), author, text))
        values = dict(window.close(at(3)))
        # a once, b reacting twice, c dropped as promotion.
        self.assertEqual(values[at(2)], 3.0)
        self.assertEqual(values[at(0)], 1.0)
        window.add(LiveChatMessage(at(1), "d", "too late"))
        self.assertEqual(window.late, 1)
        self.assertEqual(window.close(at(3)), [])
        later = dict(window.close(at(15)))
        self.assertEqual(later[at(14)], 0.0)
        self.assertEqual(window.through, at(15))

    def test_youtube_live_lines_keep_send_time_and_skip_other_items(self) -> None:
        line = youtube_line("UCchannel", "what a play", at(4.25))
        self.assertEqual(youtube_live_messages(line), [(at(4.25), "UCchannel", "what a play")])
        gift = json.dumps(
            {
                "replayChatItemAction": {
                    "actions": [{"addChatItemAction": {"item": {"giftMessageViewModel": {}}}}]
                }
            }
        )
        for skipped in [
            gift,
            "not json",
            "{}",
            json.dumps({"replayChatItemAction": {"actions": "x"}}),
        ]:
            self.assertEqual(youtube_live_messages(skipped), [])

    def test_twitch_reads_anonymously_answers_pings_and_reports_a_closed_chat(self) -> None:
        connection = FakeSocket(
            [
                b":tmi.twitch.tv 001 justinfan :Welcome\r\nPING :tmi.twitch.tv\r\n",
                b":viewer!viewer@viewer.tmi.twitch.tv PRIVMSG #streamer :no way\r\n:other!o@o PRIV",
                b"MSG #streamer :LUL\r\n",
            ]
        )
        received: list[tuple[datetime, str, str]] = []
        transport = TwitchChatTransport(
            "streamer", connect=lambda *args, **kwargs: connection, clock=lambda: at(9)
        )
        with self.assertRaises(ProviderError) as closed:
            transport.run(lambda *message: received.append(message), Event())
        self.assertEqual(closed.exception.reason, "chat_closed")
        self.assertEqual(received, [(at(9), "viewer", "no way"), (at(9), "other", "LUL")])
        self.assertTrue(connection.sent[0].startswith(b"NICK justinfan"))
        self.assertIn(b"JOIN #streamer", connection.sent[0])
        self.assertIn(b"PONG :tmi.twitch.tv\r\n", connection.sent)
        with self.assertRaises(ValueError):
            TwitchChatTransport("#bad channel")

    def test_youtube_tails_whole_lines_of_the_growing_file_until_chat_ends(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            folder = Path(scratch)
            growing = folder / "chat.live_chat.json.part"
            growing.write_text(
                youtube_line("UCa", "first", at(1)) + "\n" + youtube_line("UCb", "half", at(2))[:20]
            )

            class Finished:
                returncode = 0

                def poll(self) -> int:
                    return 0

            received: list[tuple[datetime, str, str]] = []
            transport = YouTubeChatTransport(
                "dQw4w9WgXcQ", folder, popen=lambda *args, **kwargs: Finished()
            )
            self.assertIn("live_chat", transport.command())
            with self.assertRaises(ProviderError) as ended:
                transport.run(lambda *message: received.append(message), Event())
            self.assertEqual(ended.exception.reason, "chat_ended")
            self.assertEqual(received, [(at(1), "UCa", "first")])
        with self.assertRaises(ValueError):
            YouTubeChatTransport("../../etc", Path("."), popen=subprocess.Popen)


class CombinedDetectorTests(unittest.TestCase):
    def feed(self, levels: list[float], chat: list[float | None]) -> list:
        detector = RollingMomentDetector()
        state = LiveSignalState()
        return detector.consume(state, 0, 0, levels, chat)

    def test_chat_alone_proposes_a_moment_and_agreement_scores_higher(self) -> None:
        quiet = [-40.0] * 30
        chatty: list[float | None] = [2.0] * 30
        chatty[20] = 12.0
        chat_only = self.feed(quiet, chatty)
        self.assertEqual([(p.at_ms, p.kind) for p in chat_only], [(20000, "chat")])
        loud = list(quiet)
        loud[20] = -15.0
        both = self.feed(loud, chatty)
        self.assertEqual([(p.at_ms, p.kind) for p in both], [(20000, "audio_chat")])
        audio_only = self.feed(loud, [2.0] * 30)
        self.assertEqual(audio_only[0].kind, "audio")
        self.assertGreater(both[0].score, chat_only[0].score)
        self.assertGreater(both[0].score, audio_only[0].score)
        self.assertTrue(both[0].chat_observed)

    def test_unobserved_chat_is_not_quiet_chat(self) -> None:
        loud = [-40.0] * 30
        loud[20] = -15.0
        proposals = self.feed(loud, [None] * 30)
        self.assertEqual(len(proposals), 1)
        self.assertIsNone(proposals[0].chat_percentile)
        self.assertFalse(proposals[0].chat_observed)
        # A chat gap neither proposes nor enters the chat baseline.
        state = LiveSignalState()
        RollingMomentDetector().consume(state, 0, 0, [-40.0] * 5, [None, 1.0, None, 2.0, None])
        self.assertEqual(state.chat_baseline, [1.0, 2.0])

    def test_replaying_the_same_audio_and_chat_gives_the_same_moments(self) -> None:
        levels = [-40.0 + (index % 7) for index in range(240)]
        chat: list[float | None] = [
            float(index % 5) if index % 11 else None for index in range(240)
        ]
        for index in (60, 61, 150):
            levels[index] = -12.0
        chat[150] = 25.0
        chat[200] = 30.0

        def run() -> list:
            detector, state = RollingMomentDetector(), LiveSignalState()
            proposals = []
            # Fed in segment-sized pieces, as the live loop does, through a saved and restored state.
            for start in range(0, 240, 15):
                state = LiveSignalState.model_validate_json(state.model_dump_json())
                proposals += detector.consume(
                    state, 0, start * 1000, levels[start : start + 15], chat[start : start + 15]
                )
            return proposals

        first, second = run(), run()
        self.assertEqual(first, second)
        self.assertEqual({p.at_ms for p in first} >= {60000, 150000, 200000}, True)


class SelectionTests(unittest.TestCase):
    def held(self, key: str, score: float, anchor: int) -> dict:
        return {"candidate_key": key, "evidence": {"score": score, "anchor_ms": anchor}}

    def test_ranking_keeps_the_best_and_breaks_ties_by_time(self) -> None:
        rows = [
            self.held("signal-0-3", 1.5, 3000),
            self.held("signal-0-1", 2.2, 1000),
            self.held("signal-0-2", 1.5, 2000),
        ]
        kept, dropped = rank(rows, 2)
        self.assertEqual([row["candidate_key"] for row in kept], ["signal-0-1", "signal-0-2"])
        self.assertEqual([row["candidate_key"] for row in dropped], ["signal-0-3"])
        self.assertEqual(rank(rows, -1)[0], [])
        self.assertEqual(rank(list(reversed(rows)), 2), (kept, dropped))

    def test_the_rules_hourly_limit_applies_else_the_default(self) -> None:
        policy = LiveSignalPolicy()
        self.assertEqual(clips_per_hour({"automation": None}, policy), 6)
        self.assertEqual(
            clips_per_hour({"automation": {"actions": {"clips_per_hour": 2}}}, policy), 2
        )
        self.assertEqual(
            clips_per_hour({"automation": {"actions": {"clips_per_hour": "9"}}}, policy), 6
        )
        self.assertEqual(
            clips_per_hour({"automation": {"actions": {"clips_per_hour": True}}}, policy), 6
        )


@unittest.skipUnless(os.getenv("CLIPFARM_TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class StoredSignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("live_signals_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        with self.db.connection() as connection:
            connection.execute(
                "TRUNCATE watched_channels,observer_leadership,streamer_profiles CASCADE"
            )
            connection.execute("INSERT INTO observer_leadership(id) VALUES(1)")
        streamers = Streamers(self.db)
        watch = streamers.upsert_watch(
            WatchConfig(provider="twitch", channel_id="streamer", creator="Streamer", model="m")
        )
        token = streamers.acquire_leadership("observer")
        assert token is not None
        streamers.record_observation(
            watch["id"],
            Observation(
                state="live", broadcast_id="1234", original_url="https://www.twitch.tv/streamer"
            ),
            "observer",
            token,
        )
        streamers.reconcile()
        session = streamers.claim_session("node")
        assert session is not None
        self.session = session
        self.capture = CaptureStore(
            self.db,
            Path(self.scratch.name),
            CapturePolicy(),
            validate_capture_lease,
            CaptureSessionLedger(),
        )
        self.chat = LiveChatRepository(self.db)

    def hold(self, anchor_ms: int, score: float) -> None:
        self.capture.windows.pin(
            self.session["id"],
            f"signal-0-{anchor_ms}",
            anchor_ms - 20000,
            anchor_ms + 25000,
            self.session["lease_token"],
            {"score": score, "anchor_ms": anchor_ms, "selection": "held"},
        )

    def states(self) -> dict[str, tuple[str, str | None, str | None]]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT candidate_key,state,reason,evidence->>'selection' AS selection FROM capture_windows"
            ).fetchall()
        return {
            row["candidate_key"]: (row["state"], row["reason"], row["selection"]) for row in rows
        }

    def test_each_interval_keeps_its_best_moment_within_the_hourly_limit(self) -> None:
        for anchor, score in [(60_000, 1.2), (120_000, 2.4), (240_000, 1.9), (400_000, 1.1)]:
            self.hold(anchor, score)
        session = {**self.session, "automation": {"actions": {"clips_per_hour": 1}}}
        state = LiveSignalState(processed_end_ms=200_000)
        # The first interval runs to 300 s; it stays open until its moments' postroll has been analysed.
        self.assertEqual(
            select_moments(self.capture, session, state, LiveSignalPolicy(), 200_000), 0
        )
        state.processed_end_ms = 330_000
        self.assertEqual(
            select_moments(self.capture, session, state, LiveSignalPolicy(), 330_000), 1
        )
        windows = self.states()
        self.assertEqual(windows["signal-0-120000"], ("pending", None, "selected"))
        self.assertEqual(windows["signal-0-240000"], ("discarded", "outranked", "held"))
        self.assertEqual(windows["signal-0-60000"][1], "outranked")
        # The next interval's moment is dropped: one clip an hour is already kept.
        state.processed_end_ms = 700_000
        self.assertEqual(
            select_moments(self.capture, session, state, LiveSignalPolicy(), 700_000), 0
        )
        self.assertEqual(self.states()["signal-0-400000"], ("discarded", "hourly_limit", "held"))
        self.assertEqual(state.selection_through_ms, 600_000)

    def test_a_finished_stream_ranks_what_it_still_holds(self) -> None:
        self.hold(30_000, 1.0)
        draining = {**self.session, "state": "draining"}
        state = LiveSignalState(processed_end_ms=60_000)
        self.assertEqual(
            select_moments(self.capture, draining, state, LiveSignalPolicy(), 90_000), 0
        )
        state.processed_end_ms = 90_000
        self.assertEqual(
            select_moments(self.capture, draining, state, LiveSignalPolicy(), 90_000), 1
        )

    def test_chat_is_saved_per_second_and_lines_up_with_the_audio_it_reacts_to(self) -> None:
        session_id = self.session["id"]

        class Transport:
            source = "twitch_irc"

            def run(self, emit, stop: Event) -> None:
                for second, author in [(10, "a"), (10, "b"), (11, "a"), (40, "c")]:
                    emit(at(second), author, "no way")
                raise ProviderError("chat_closed")

        times = iter([at(0), at(60), at(60)])
        ingest = ChatIngest(self.chat, session_id, Transport, clock=lambda: next(times))
        self.assertEqual(ingest._read(Event()), "chat_closed")
        stored = self.chat.state(session_id)
        assert stored is not None
        self.assertEqual((stored["availability"], stored["source"]), ("available", "twitch_irc"))
        self.assertEqual(stored["observed_through"], at(58))
        # Chat started at its first message; its first ten seconds cannot see a full window, so they are not saved.
        self.assertEqual(self.chat.between(session_id, at(0), at(10)), {})
        # Each chatter reacting counts twice; the window trails ten seconds.
        chatters = chat_for_segment(self.chat, session_id, at(4), 8, delay_ms=6000)
        self.assertEqual(chatters, [4.0, 4.0, 4.0, 4.0, 4.0, 4.0, 4.0, 4.0])
        self.assertEqual(
            chat_for_segment(self.chat, session_id, at(56), 3, delay_ms=0), [0.0, 0.0, None]
        )
        policy = LiveSignalPolicy()
        self.assertFalse(chat_pending(self.chat, session_id, at(50), policy, at(60)))
        self.assertTrue(chat_pending(self.chat, session_id, at(55), policy, at(60)))
        self.assertFalse(chat_pending(self.chat, session_id, at(55), policy, at(200)))
        self.chat.set_state(session_id, "unavailable", "chat_closed")
        self.assertFalse(chat_pending(self.chat, session_id, at(55), policy, at(60)))

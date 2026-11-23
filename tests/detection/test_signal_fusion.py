import itertools
import json
import unittest
from collections.abc import Sequence

from clip_factory.features.detection import (
    ChatMessage,
    FusionPolicy,
    SignalSeries,
    audio_rise_series,
    chat_series,
    chat_top_words,
    fuse_signals,
    heatmap_series,
    parse_youtube_chat_replay,
    percentile_ranks,
    reaction_delay_ms,
)

TEN_MINUTES_S = 600
TEN_MINUTES_MS = TEN_MINUTES_S * 1000
QUIET_DBFS = -30.0
TALK_DBFS = -20.0
SHOUT_DBFS = -5.0


def series(name: str, values: Sequence[float | None], family: str = "audio") -> SignalSeries:
    return SignalSeries(name, family, f"{name}-test", tuple(values))  # type: ignore[arg-type]


def spikes(length: int, at: dict[int, float], base: float = 0.0) -> list[float | None]:
    return [at.get(step, base) for step in range(length)]


def replay_line(offset_ms: int, author: str, text: str) -> str:
    renderer = {"authorExternalChannelId": author, "message": {"runs": [{"text": text}]}}
    action = {
        "videoOffsetTimeMsec": str(offset_ms),
        "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": renderer}}}],
    }
    return json.dumps({"replayChatItemAction": action})


class SignalSeriesTests(unittest.TestCase):
    def test_audio_rise_scores_only_loud_rises_over_the_baseline(self) -> None:
        levels: list[float | None] = [*([TALK_DBFS] * 60), SHOUT_DBFS, QUIET_DBFS, None]
        rise = audio_rise_series(levels).values
        self.assertEqual(rise[30], 0.0)
        self.assertAlmostEqual(rise[60] or 0.0, SHOUT_DBFS - TALK_DBFS)
        self.assertEqual(rise[61], 0.0)
        self.assertIsNone(rise[62])

    def test_shifting_moves_a_reaction_back_and_marks_the_tail_unobserved(self) -> None:
        shifted = series("chat", [0.0, 0.0, 5.0, 0.0]).shifted_earlier(2000)
        self.assertEqual(shifted.values, (5.0, 0.0, None, None))

    def test_percentiles_rank_a_long_quiet_tie_low(self) -> None:
        ranks = percentile_ranks([0.0] * 8 + [1.0, 2.0, None])
        self.assertEqual(ranks[0], 0.0)
        self.assertEqual(ranks[9], 0.9)
        self.assertIsNone(ranks[10])


class AudienceSignalTests(unittest.TestCase):
    def test_heatmap_fills_seconds_and_rejects_malformed_graphs(self) -> None:
        graph = [
            {"start_time": 0.0, "end_time": 2.0, "value": 0.2},
            {"start_time": 2.0, "end_time": 4.0, "value": 1.0},
        ]
        heat = heatmap_series(graph, 5000)
        assert heat is not None
        self.assertEqual(heat.values, (0.2, 0.2, 1.0, 1.0, None))
        self.assertIsNone(heatmap_series(None, 5000))
        self.assertIsNone(heatmap_series([{"start_time": "x"}], 5000))

    def test_chat_replay_parses_text_and_skips_malformed_lines(self) -> None:
        lines = [
            replay_line(1500, "a", "LMAO"),
            "not json",
            json.dumps({"other": 1}),
            replay_line(-5, "b", "x"),
        ]
        self.assertEqual(parse_youtube_chat_replay(lines), [ChatMessage(1500, "a", "LMAO")])

    def test_chat_counts_distinct_chatters_weights_reactions_and_drops_noise(self) -> None:
        messages = [ChatMessage(0, "spammer", "hi")] * 50 + [
            ChatMessage(1000, "a", "KEKW"),
            ChatMessage(1000, "b", "join the giveaway https://x"),
        ]
        chat = chat_series(messages, 3000, window_seconds=2)
        assert chat is not None
        self.assertEqual(chat.values, (1.0, 3.0, 2.0))

    def test_empty_chat_is_unavailable_not_quiet(self) -> None:
        self.assertIsNone(chat_series([], TEN_MINUTES_MS))
        self.assertIsNone(
            chat_series([ChatMessage(0, "a", "follow me on discord.gg/x")], TEN_MINUTES_MS)
        )

    def test_top_words_quote_the_window(self) -> None:
        messages = [ChatMessage(1000, author, "no way he crashed") for author in "abc"] + [
            ChatMessage(9000, "d", "later")
        ]
        self.assertEqual(chat_top_words(messages, 0, 5000, count=2), ["no", "way"])

    def test_reaction_delay_finds_the_lag_or_falls_back(self) -> None:
        cause = [0.0] * TEN_MINUTES_S
        for step in range(30, TEN_MINUTES_S - 30, 60):
            cause[step] = 10.0
        reaction = [0.0] * 8 + cause[:-8]
        self.assertEqual(
            reaction_delay_ms(series("audio_rise", cause), series("chat", reaction, "audience")),
            8000,
        )
        flat = series("chat", [1.0] * TEN_MINUTES_S, "audience")
        self.assertEqual(
            reaction_delay_ms(series("audio_rise", cause), flat, default_delay_ms=6000), 6000
        )


class FusionTests(unittest.TestCase):
    def test_agreeing_signals_rank_above_a_single_louder_spike(self) -> None:
        audio = series("audio_rise", spikes(TEN_MINUTES_S, {100: 30.0, 400: 12.0}))
        heat = series("heatmap", spikes(TEN_MINUTES_S, {400: 1.0}, base=0.1), "audience")
        pool = fuse_signals([audio, heat], TEN_MINUTES_MS)
        self.assertEqual(pool[0].anchor_ms, 400_000)
        self.assertEqual(sorted(pool[0].nominated_by), ["audio_rise", "heatmap"])
        self.assertEqual(pool[0].agreeing_families, ["audio", "audience"])
        self.assertTrue(any(candidate.anchor_ms == 100_000 for candidate in pool))

    def test_windows_put_the_peak_late_and_never_overlap(self) -> None:
        audio = series("audio_rise", spikes(TEN_MINUTES_S, {100: 30.0, 110: 29.0, 300: 20.0}))
        pool = fuse_signals([audio], TEN_MINUTES_MS, FusionPolicy(peak_separation_ms=5000))
        first = next(candidate for candidate in pool if candidate.anchor_ms == 100_000)
        self.assertEqual((first.start_ms, first.end_ms), (75_000, 112_000))
        ordered = sorted(pool, key=lambda candidate: candidate.start_ms)
        for left, right in itertools.pairwise(ordered):
            self.assertLessEqual(left.end_ms, right.start_ms)

    def test_missing_signals_are_left_out_not_scored_zero(self) -> None:
        audio = series("audio_rise", spikes(TEN_MINUTES_S, {200: 20.0}))
        silent_chat = series("chat", [None] * TEN_MINUTES_S, "audience")
        pool = fuse_signals([audio, silent_chat], TEN_MINUTES_MS)
        self.assertEqual(list(pool[0].contributions), ["audio_rise"])

    def test_each_signal_keeps_reserved_slots_against_a_dominant_signal(self) -> None:
        loud = series(
            "audio_rise",
            spikes(TEN_MINUTES_S, {step: 50.0 - step / 100 for step in range(20, 580, 40)}),
        )
        heat = series(
            "heatmap", spikes(TEN_MINUTES_S, {step: 1.0 for step in (35, 75)}, base=0.0), "audience"
        )
        policy = FusionPolicy(max_candidates=3, reserved_per_signal=1, peak_separation_ms=1000)
        pool = fuse_signals([loud, heat], TEN_MINUTES_MS, policy)
        self.assertEqual(len(pool), 3)
        self.assertTrue(any("heatmap" in candidate.nominated_by for candidate in pool))

    def test_owner_picks_are_kept_and_not_overlapped(self) -> None:
        audio = series("audio_rise", spikes(TEN_MINUTES_S, {100: 30.0, 500: 25.0}))
        pool = fuse_signals(
            [audio], TEN_MINUTES_MS, FusionPolicy(max_candidates=1), keep=[(90_000, 130_000)]
        )
        self.assertEqual(
            [(candidate.start_ms, candidate.end_ms) for candidate in pool], [(90_000, 130_000)]
        )
        self.assertEqual(pool[0].nominated_by, ["audio_rise"])

    def test_peaks_near_a_kept_pick_join_it_instead_of_offering_the_same_event(self) -> None:
        audio = series("audio_rise", spikes(TEN_MINUTES_S, {150: 30.0, 300: 25.0}))
        kept = (90_000, 130_000)
        pool = fuse_signals([audio], TEN_MINUTES_MS, FusionPolicy(), keep=[kept])
        windows = [(candidate.start_ms, candidate.end_ms) for candidate in pool]
        self.assertIn(kept, windows)
        clearance = FusionPolicy().kept_clearance_ms
        for start, end in windows:
            if (start, end) != kept:
                self.assertTrue(start >= kept[1] + clearance or end <= kept[0] - clearance)
        self.assertTrue(any(start <= 300_000 < end for start, end in windows))


if __name__ == "__main__":
    unittest.main()

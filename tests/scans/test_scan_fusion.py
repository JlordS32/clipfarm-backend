import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from clip_factory.features.detection import ChatMessage, FusionPolicy
from clip_factory.features.providers import ChatReplay, ProviderError, RecordedMedia, ResolvedMedia
from clip_factory.features.scans.fusion import AudienceSignals, fuse_scan, gather_audience

YOUTUBE_URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"
TWITCH_URL = "https://www.twitch.tv/videos/123456789"
TEN_MINUTES_MS = 600_000
CHUNK_MS = 300_000
TALK_DBFS = -20.0
SHOUT_DBFS = -4.0
REPLAY_BYTES = 1024
REPLAY_SECONDS = 30


def recording(*, heatmap: object = None, was_live: bool = False) -> RecordedMedia:
    media = ResolvedMedia("iatsOnNoLiI", YOUTUBE_URL, "https://media.example/video")
    return RecordedMedia(media, "creator", TEN_MINUTES_MS, heatmap=heatmap, was_live=was_live)


def level_rows(shouts: dict[int, float]) -> list[dict[str, object]]:
    levels = [shouts.get(second, TALK_DBFS) for second in range(TEN_MINUTES_MS // 1000)]
    return [
        {"start_ms": 0, "levels": levels[:300]},
        {"start_ms": CHUNK_MS, "levels": levels[300:]},
    ]


def replay_line(offset_ms: int, author: str, text: str) -> str:
    renderer = {"authorExternalChannelId": author, "message": {"runs": [{"text": text}]}}
    action = {
        "videoOffsetTimeMsec": str(offset_ms),
        "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": renderer}}}],
    }
    return json.dumps({"replayChatItemAction": action})


class GatherAudienceTests(unittest.TestCase):
    def test_twitch_has_no_audience_signals_yet(self) -> None:
        with TemporaryDirectory() as scratch:
            audience = gather_audience(
                TWITCH_URL,
                recording(),
                Path(scratch),
                self.fail_fetch,
                byte_limit=1,
                timeout_seconds=1,
            )
        self.assertEqual(
            audience.unavailable,
            {"heatmap": "unsupported_provider", "chat": "unsupported_provider"},
        )

    def test_recording_that_was_not_live_skips_the_chat_download(self) -> None:
        with TemporaryDirectory() as scratch:
            audience = gather_audience(
                YOUTUBE_URL,
                recording(),
                Path(scratch),
                self.fail_fetch,
                byte_limit=1,
                timeout_seconds=1,
            )
        self.assertEqual(audience.unavailable, {"heatmap": "no_heatmap", "chat": "no_chat_replay"})

    def test_partial_replay_marks_where_chat_stops(self) -> None:
        def fetch(
            url: str, destination: Path, byte_limit: int, timeout: int, progress: object = None
        ) -> ChatReplay:
            self.assertEqual(
                (url, byte_limit, timeout), (YOUTUBE_URL, REPLAY_BYTES, REPLAY_SECONDS)
            )
            path = destination / "chat.live_chat.json.part"
            lines = [replay_line(1000, "a", "LMAO"), replay_line(90_000, "b", "no way"), "{broken"]
            path.write_text("\n".join(lines), encoding="utf-8")
            return ChatReplay(path, complete=False)

        with TemporaryDirectory() as scratch:
            audience = gather_audience(
                YOUTUBE_URL,
                recording(was_live=True),
                Path(scratch),
                fetch,
                byte_limit=REPLAY_BYTES,
                timeout_seconds=REPLAY_SECONDS,
            )
        self.assertEqual(len(audience.chat or []), 2)
        self.assertEqual(audience.chat_observed_until_ms, 90_000)

    def test_failed_download_is_unavailable(self) -> None:
        def fetch(
            url: str, destination: Path, byte_limit: int, timeout: int, progress: object = None
        ) -> ChatReplay:
            raise ProviderError("chat_replay_unavailable")

        with TemporaryDirectory() as scratch:
            audience = gather_audience(
                YOUTUBE_URL,
                recording(was_live=True),
                Path(scratch),
                fetch,
                byte_limit=1,
                timeout_seconds=1,
            )
        self.assertIsNone(audience.chat)
        self.assertEqual(audience.unavailable["chat"], "fetch_failed")

    def fail_fetch(
        self, url: str, destination: Path, byte_limit: int, timeout: int, progress: object = None
    ) -> ChatReplay:
        raise AssertionError("chat replay must not be fetched")


class FuseScanTests(unittest.TestCase):
    def fuse(self, audience: AudienceSignals, keep: list[tuple[int, int]] | None = None, rows=None):  # type: ignore[no-untyped-def]
        return fuse_scan(
            level_rows=rows if rows is not None else level_rows({100: SHOUT_DBFS, 400: SHOUT_DBFS}),
            coverage=[[0, TEN_MINUTES_MS]],
            scan_end_ms=TEN_MINUTES_MS,
            audience=audience,
            keep=keep or [],
            max_candidates=10,
            policy=FusionPolicy(),
        )

    def test_audio_only_scan_reports_unavailable_audience(self) -> None:
        fusion = self.fuse(AudienceSignals(unavailable={"chat": "no_chat_replay"}))
        assert fusion is not None
        states = {signal["name"]: (signal["state"], signal["reason"]) for signal in fusion.signals}
        self.assertEqual(
            states,
            {
                "audio_rise": ("available", None),
                "heatmap": ("unavailable", "no_heatmap"),
                "chat": ("unavailable", "no_chat_replay"),
            },
        )
        anchors = sorted(window.anchor_ms for window in fusion.windows)
        self.assertEqual(anchors, [100_000, 400_000])
        self.assertGreater(fusion.windows[0].strength, 10)
        self.assertIn("Audio rose", fusion.windows[0].evidence["summary"])

    def test_heatmap_and_chat_agreement_lead_the_pool_with_chat_words(self) -> None:
        heatmap = [
            {
                "start_time": float(second),
                "end_time": second + 6.0,
                "value": 1.0 if second == 396 else 0.1,
            }
            for second in range(0, 600, 6)
        ]
        chat = [
            ChatMessage(406_000 + index * 100, f"viewer{index}", "KEKW no way")
            for index in range(30)
        ] + [ChatMessage(second * 1000, "regular", "hello") for second in range(0, 600, 20)]
        fusion = self.fuse(AudienceSignals(heatmap=heatmap, chat=chat))
        assert fusion is not None
        best = fusion.windows[0]
        self.assertTrue(best.start_ms <= 400_000 < best.end_ms)
        self.assertEqual(best.evidence["agreeing_families"], ["audio", "audience"])
        self.assertIn("kekw", best.evidence["chat_words"])
        names = {item["name"] for item in best.signals}
        self.assertEqual(names, {"audio_rise", "heatmap", "chat"})
        chat_status = next(signal for signal in fusion.signals if signal["name"] == "chat")
        self.assertIn("reaction_delay_ms", chat_status)

    def test_lanes_downsample_each_signal_and_keep_its_peak(self) -> None:
        heatmap = [{"start_time": 0.0, "end_time": 600.0, "value": 0.2}]
        fusion = self.fuse(AudienceSignals(heatmap=heatmap))
        assert fusion is not None and fusion.lanes is not None
        self.assertEqual(fusion.lanes["step_ms"], 1000)
        lanes = {lane["name"]: lane for lane in fusion.lanes["lanes"]}
        self.assertEqual(set(lanes), {"audio_rise", "heatmap"})
        self.assertEqual(len(lanes["audio_rise"]["values"]), 600)
        self.assertGreater(lanes["audio_rise"]["values"][100], 10)
        self.assertEqual(lanes["heatmap"]["unit"], "replay share")

        twelve_minutes = [{"start_ms": 0, "levels": [TALK_DBFS] * 1200}]
        stretched = fuse_scan(
            level_rows=twelve_minutes,
            coverage=[[0, 1_200_000]],
            scan_end_ms=1_200_000,
            audience=AudienceSignals(),
            keep=[],
            max_candidates=10,
            policy=FusionPolicy(),
        )
        assert stretched is not None and stretched.lanes is not None
        self.assertEqual(stretched.lanes["step_ms"], 2000)
        self.assertEqual(len(stretched.lanes["lanes"][0]["values"]), 600)

    def test_picked_windows_are_kept_apart_from_new_candidates(self) -> None:
        fusion = self.fuse(AudienceSignals(), keep=[(90_000, 130_000)])
        assert fusion is not None
        self.assertEqual(list(fusion.kept), [(90_000, 130_000)])
        for window in fusion.windows:
            self.assertTrue(window.end_ms <= 90_000 or window.start_ms >= 130_000)

    def test_scan_without_stored_levels_keeps_its_audio_candidates(self) -> None:
        self.assertIsNone(self.fuse(AudienceSignals(), rows=[]))
        partial = level_rows({100: SHOUT_DBFS})[:1]
        self.assertIsNone(self.fuse(AudienceSignals(), rows=partial))


if __name__ == "__main__":
    unittest.main()

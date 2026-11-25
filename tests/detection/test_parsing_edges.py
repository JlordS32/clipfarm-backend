import json
import unittest
from types import SimpleNamespace
from typing import Any

from clip_factory.features.detection import heatmap_series, parse_youtube_chat_replay
from clip_factory.features.providers.channel_profiles import (
    _channel_avatar,
    channel_page_url,
    normalized_channel,
    resolve_channel_link,
)
from clip_factory.features.providers.contracts import ChannelIdentity, ProviderError

CHANNEL = "UC" + "a" * 22


def line(offset: object, *items: dict[str, Any]) -> str:
    return json.dumps(
        {"replayChatItemAction": {"videoOffsetTimeMsec": offset, "actions": list(items)}}
    )


def message(author: str | None, *runs: dict[str, Any]) -> dict[str, Any]:
    renderer: dict[str, Any] = {"message": {"runs": list(runs)}}
    if author is not None:
        renderer["authorExternalChannelId"] = author
    return {"addChatItemAction": {"item": {"liveChatTextMessageRenderer": renderer}}}


class ChatReplayParsingTests(unittest.TestCase):
    def test_text_and_emoji_become_messages_and_bad_lines_are_skipped(self) -> None:
        lines = [
            line("5000", message("a", {"text": "no way "}, {"emoji": {"emojiId": "😂"}})),
            line(
                "6000",
                message("b", {"emoji": {"emojiId": "UCcustom/abc", "shortcuts": [":kekw:"]}}),
            ),
            line("7000", message(None, {"text": "anonymous"})),
            line("8000", message("c")),
            line("bad", message("d", {"text": "no offset"})),
            line("-1", message("e", {"text": "before the start"})),
            line("9000", {"addChatItemAction": {"item": {"liveChatPaidMessageRenderer": {}}}}),
            "{not json",
            json.dumps({"other": {}}),
        ]
        messages = parse_youtube_chat_replay(lines)
        self.assertEqual(
            [(item.offset_ms, item.author, item.text) for item in messages],
            [(5000, "a", "no way 😂"), (6000, "b", ":kekw:")],
        )

    def test_heatmap_without_usable_markers_is_no_signal(self) -> None:
        self.assertIsNone(heatmap_series([], 10_000))
        self.assertIsNone(heatmap_series([{"start_time": 0, "end_time": "1", "value": 1}], 10_000))
        self.assertIsNone(
            heatmap_series([{"start_time": 0, "end_time": float("nan"), "value": 1}], 10_000)
        )
        series = heatmap_series([{"start_time": 0, "end_time": 2, "value": 0.5}], 4_000)
        assert series is not None
        self.assertEqual(series.values, (0.5, 0.5, None, None))


class ChannelIdentityTests(unittest.TestCase):
    def probe(self, metadata: dict[str, Any]) -> Any:
        return lambda url: SimpleNamespace(metadata=metadata)

    def test_channel_links_resolve_by_handle_id_or_twitch_login(self) -> None:
        youtube = self.probe(
            {"channel_id": CHANNEL, "channel": " Streamer ", "uploader_id": "@streamer"}
        )
        by_handle = resolve_channel_link("https://www.youtube.com/@Streamer/streams", youtube)
        self.assertEqual((by_handle.channel_id, by_handle.name), (CHANNEL, "Streamer"))
        self.assertEqual(
            resolve_channel_link(f"https://www.youtube.com/channel/{CHANNEL}", youtube).channel_id,
            CHANNEL,
        )
        self.assertEqual(
            resolve_channel_link(
                "https://www.twitch.tv/Streamer/", youtube, image=lambda _url: None
            ),
            ChannelIdentity("twitch", "streamer"),
        )

    def test_untrusted_links_and_mismatched_channels_are_refused(self) -> None:
        for link in (
            "http://www.youtube.com/@streamer",
            "https://user@www.youtube.com/@streamer",
            "https://evil.test/@streamer",
        ):
            with self.subTest(link=link), self.assertRaises(ValueError):
                resolve_channel_link(link, self.probe({}))
        with self.assertRaisesRegex(ProviderError, "channel_identity_mismatch"):
            resolve_channel_link(
                f"https://www.youtube.com/channel/{CHANNEL}",
                self.probe({"channel_id": "UC" + "b" * 22}),
            )
        with self.assertRaisesRegex(ProviderError, "channel_identity_missing"):
            resolve_channel_link(
                "https://www.youtube.com/@streamer", self.probe({"channel_id": "nope"})
            )

    def test_avatar_is_a_square_image_on_youtube_avatar_hosts(self) -> None:
        good = "https://yt3.ggpht.com/avatar=s176"
        thumbnails = [
            {"id": "avatar_uncropped", "url": good},
            {"url": "https://evil.test/avatar.png", "width": 88, "height": 88},
            {"url": good + "-wide", "width": 1060, "height": 175},
            {"url": good + "-low", "preference": -1},
            {"url": good, "width": 176, "height": 176},
        ]
        self.assertEqual(_channel_avatar({"thumbnails": thumbnails}), good)
        self.assertIsNone(_channel_avatar({"thumbnails": "not a list"}))

    def test_channels_normalise_and_page_urls_round_trip(self) -> None:
        self.assertEqual(
            normalized_channel("youtube", "@Streamer"), ChannelIdentity("youtube", "@streamer")
        )
        self.assertEqual(
            normalized_channel("twitch", "Streamer"), ChannelIdentity("twitch", "streamer")
        )
        self.assertIsNone(normalized_channel("youtube", "not a channel"))
        self.assertIsNone(normalized_channel("kick", "streamer"))
        self.assertEqual(
            channel_page_url(ChannelIdentity("youtube", "@streamer")),
            "https://www.youtube.com/@streamer",
        )
        self.assertEqual(
            channel_page_url(ChannelIdentity("youtube", CHANNEL)),
            f"https://www.youtube.com/channel/{CHANNEL}",
        )


if __name__ == "__main__":
    unittest.main()

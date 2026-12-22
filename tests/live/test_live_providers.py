import json
import sys
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from yt_dlp import YoutubeDL

from clip_factory.features.providers import (
    ProbeResult,
    ProviderError,
    ResolvedMedia,
    TwitchCredentials,
    TwitchProvider,
    YouTubeProvider,
    twitch_channel_url,
    youtube_channel_url,
)
from clip_factory.features.providers.probe import media_format

CHANNEL = "UC" + "a" * 22
VIDEO = "abcdefghijk"
PLAYBACK = "https://manifest.googlevideo.com/live.m3u8?signature=private"


def offered(name: str, protocol: str, kind: str, height: int = 1080) -> dict[str, object]:
    codecs = {
        "video": ("avc1", "none"),
        "audio": ("none", "mp4a"),
        "both": ("avc1", "mp4a"),
    }[kind]
    return {
        "format_id": name,
        "protocol": protocol,
        "url": f"https://media.googlevideo.com/{name}",
        "ext": "m4a" if kind == "audio" else "mp4",
        "vcodec": codecs[0],
        "acodec": codecs[1],
        "height": None if kind == "audio" else height,
    }


def chosen_format(*formats: dict[str, object], max_height: int = 1080) -> str:
    options = {"quiet": True, "simulate": True, "format": media_format(max_height)}
    with YoutubeDL(options) as downloader:
        details = {"id": VIDEO, "title": "Stream", "extractor": "test", "formats": list(formats)}
        return str(downloader.process_video_result(details)["format_id"])


class MediaFormatTests(unittest.TestCase):
    direct = (offered("direct-video", "https", "video"), offered("direct-audio", "https", "audio"))

    def test_hls_is_chosen_over_direct_links(self) -> None:
        hls = (
            offered("hls-video", "m3u8_native", "video"),
            offered("hls-audio", "m3u8_native", "audio"),
        )
        self.assertEqual(chosen_format(*hls, *self.direct), "hls-video+hls-audio")
        muxed = offered("hls-both", "m3u8_native", "both")
        self.assertEqual(chosen_format(muxed, *self.direct), "hls-both")

    def test_direct_links_are_used_when_there_is_no_hls(self) -> None:
        self.assertEqual(chosen_format(*self.direct), "direct-video+direct-audio")

    def test_the_height_limit_applies_to_hls(self) -> None:
        self.assertEqual(
            chosen_format(
                offered("hls-1080", "m3u8_native", "both", 1080),
                offered("hls-720", "m3u8_native", "both", 720),
                max_height=720,
            ),
            "hls-720",
        )


class LiveProviderTests(unittest.TestCase):
    def youtube_metadata(self, **updates: object) -> dict[str, object]:
        return {
            "id": VIDEO,
            "channel_id": CHANNEL,
            "live_status": "is_live",
            "title": "Public title",
            "categories": ["Gaming"],
            "vcodec": "h264",
            "acodec": "aac",
            "url": PLAYBACK,
            **updates,
        }

    def test_channel_identifiers_prevent_arbitrary_transport_urls(self) -> None:
        self.assertEqual(
            youtube_channel_url(CHANNEL), f"https://www.youtube.com/channel/{CHANNEL}/live"
        )
        self.assertEqual(youtube_channel_url("@creator"), "https://www.youtube.com/@creator/live")
        self.assertEqual(twitch_channel_url("creator_1"), "https://www.twitch.tv/creator_1")
        for invalid in ["https://localhost/path", "@bad/path", "--config", "x\noption"]:
            with self.assertRaises(ValueError):
                youtube_channel_url(invalid)
            with self.assertRaises(ValueError):
                twitch_channel_url(invalid)

    def test_live_observation_contains_only_public_identity_and_category(self) -> None:
        provider = YouTubeProvider(lambda url: ProbeResult(self.youtube_metadata()))
        observation = provider.observe(CHANNEL)
        self.assertEqual(observation.state, "live")
        self.assertEqual(observation.broadcast_id, VIDEO)
        self.assertEqual(observation.category, "Gaming")
        self.assertEqual(observation.chat_state, "unavailable")
        self.assertNotIn("private", repr(observation))
        self.assertEqual(observation.original_url, f"https://www.youtube.com/watch?v={VIDEO}")
        self.assertEqual((observation.viewers, observation.started_at), (None, None))
        counted = YouTubeProvider(
            lambda url: ProbeResult(
                self.youtube_metadata(concurrent_view_count=3834, release_timestamp=1796000000)
            )
        ).observe(CHANNEL)
        self.assertEqual(counted.viewers, 3834)
        self.assertEqual(counted.started_at, datetime.fromtimestamp(1796000000, UTC))
        garbled = YouTubeProvider(
            lambda url: ProbeResult(
                self.youtube_metadata(concurrent_view_count=True, release_timestamp="soon")
            )
        ).observe(CHANNEL)
        self.assertEqual((garbled.viewers, garbled.started_at), (None, None))

    def test_unknown_is_not_conflated_with_confirmed_offline(self) -> None:
        def unavailable(url: str) -> ProbeResult:
            raise ProviderError("provider_timeout")

        self.assertEqual(YouTubeProvider(unavailable).observe(CHANNEL).state, "unknown")
        provider = YouTubeProvider(lambda url: ProbeResult(reason="channel_offline"))
        self.assertEqual(provider.observe(CHANNEL).state, "offline")
        for status in ["not_live", "is_upcoming", "was_live", "post_live"]:
            provider = YouTubeProvider(
                lambda url, status=status: ProbeResult(self.youtube_metadata(live_status=status))
            )
            self.assertEqual(provider.observe(CHANNEL).state, "offline")
        provider = YouTubeProvider(lambda url: ProbeResult(self.youtube_metadata(live_status=None)))
        self.assertEqual(provider.observe(CHANNEL).state, "unknown")

    def test_resolver_supports_muxed_and_separate_audio_video(self) -> None:
        provider = YouTubeProvider(lambda url: ProbeResult(self.youtube_metadata()))
        muxed = provider.resolve(CHANNEL, VIDEO)
        self.assertEqual(muxed.video_url, PLAYBACK)
        self.assertIsNone(muxed.audio_url)
        self.assertNotIn("private", repr(muxed))
        metadata = self.youtube_metadata(
            requested_formats=[
                {"vcodec": "h264", "acodec": "none", "url": PLAYBACK},
                {
                    "vcodec": "none",
                    "acodec": None,
                    "audio_ext": "mp4",
                    "url": PLAYBACK + "&audio=1",
                },
            ]
        )
        separate = YouTubeProvider(lambda url: ProbeResult(metadata)).resolve(CHANNEL, VIDEO)
        self.assertEqual(separate.audio_url, PLAYBACK + "&audio=1")

    def test_wrong_channel_broadcast_and_missing_audio_fail_closed(self) -> None:
        for update in [
            {"id": "12345678901"},
            {"channel_id": "UC" + "b" * 22},
            {"live_status": "post_live"},
            {"acodec": "none"},
            {"url": "https://localhost/private"},
            {"url": "https://googlevideo.com.evil.example/private"},
        ]:
            provider = YouTubeProvider(
                lambda url, update=update: ProbeResult(self.youtube_metadata(**update))
            )
            with self.assertRaises(ProviderError):
                provider.resolve(CHANNEL, VIDEO)
        provider = YouTubeProvider(
            lambda url: ProbeResult(self.youtube_metadata(channel_id="UC" + "b" * 22))
        )
        self.assertEqual(provider.observe(CHANNEL).state, "unknown")

    def test_runtime_urls_reject_credentials_controls_and_protocols(self) -> None:
        for url in [
            "file:///private",
            "http://example.com",
            "https://user:secret@example.com",
            "https://example.com/\n",
        ]:
            with self.assertRaises(ValueError):
                ResolvedMedia(VIDEO, "https://www.youtube.com/watch?v=" + VIDEO, url)

    def test_twitch_live_offline_unknown_and_credentials_are_distinct(self) -> None:
        credentials = TwitchCredentials("private-client", "private-token")
        self.assertNotIn("private", repr(credentials))
        self.assertEqual(TwitchProvider().observe("creator").reason, "auth_required")

        def request(endpoint: str, query: dict[str, str], credentials: TwitchCredentials) -> dict:
            return (
                {"data": [{"id": "42", "login": "creator"}]}
                if endpoint == "users"
                else {
                    "data": [
                        {
                            "id": "1234",
                            "user_id": "42",
                            "game_name": "Game",
                            "title": "Title",
                            "viewer_count": 17,
                            "started_at": "2026-11-29T01:02:03Z",
                        }
                    ]
                }
            )

        observation = TwitchProvider(credentials, request=request).observe("creator")
        self.assertEqual((observation.state, observation.broadcast_id), ("live", "1234"))
        self.assertEqual(observation.viewers, 17)
        self.assertEqual(observation.started_at, datetime(2026, 11, 29, 1, 2, 3, tzinfo=UTC))
        unknown = TwitchProvider(credentials, request=lambda *args: {"data": []}).observe("creator")
        self.assertEqual(unknown.reason, "channel_unavailable")
        offline = TwitchProvider(
            credentials,
            request=lambda endpoint, *args: {
                "data": [{"id": "42", "login": "creator"}] if endpoint == "users" else []
            },
        ).observe("creator")
        self.assertEqual(offline.state, "offline")

    def test_probe_executes_without_config_cookies_or_shell_and_bounds_output(self) -> None:
        from clip_factory.features.providers.probe import probe_metadata

        result = self.youtube_metadata()
        process_code = "import sys;sys.stdout.write(" + repr(json.dumps(result)) + ")"
        import subprocess

        real_popen = subprocess.Popen
        calls: list[list[str]] = []

        def fixture_popen(command: list[str], **kwargs: object) -> subprocess.Popen:
            calls.append(command)
            return real_popen([sys.executable, "-c", process_code], **kwargs)

        with patch("clip_factory.features.providers.probe.subprocess.Popen", fixture_popen):
            actual = probe_metadata("https://www.youtube.com/@creator/live")
        self.assertEqual(actual.metadata["id"], VIDEO)
        self.assertIn("--ignore-config", calls[0])
        self.assertIn("--no-plugin-dirs", calls[0])
        self.assertIn("--no-cookies-from-browser", calls[0])
        self.assertIn("--no-cache-dir", calls[0])
        self.assertNotIn("private", repr(actual))

    def test_probe_failures_are_bounded_and_never_echo_transport_secrets(self) -> None:
        import subprocess

        from clip_factory.features.providers.probe import probe_metadata

        real_popen = subprocess.Popen
        cases = [
            ("import time;time.sleep(5)", "provider_timeout", 4096),
            ("import sys;sys.stdout.write('x'*8192)", "provider_response_too_large", 4096),
            ("print('not json')", "invalid_provider_response", 4096),
            (
                "import sys;sys.stderr.write('secret https://private/token');sys.exit(1)",
                "provider_unavailable",
                4096,
            ),
        ]
        for code, reason, maximum in cases:
            with (
                self.subTest(reason=reason),
                patch(
                    "clip_factory.features.providers.probe.subprocess.Popen",
                    lambda command, code=code, **kwargs: real_popen(
                        [sys.executable, "-c", code], **kwargs
                    ),
                ),
                patch("clip_factory.features.providers.probe.PROBE_TIMEOUT_SECONDS", 0.1),
                patch("clip_factory.features.providers.probe.MAXIMUM_METADATA_BYTES", maximum),
            ):
                with self.assertRaises(ProviderError) as caught:
                    probe_metadata("https://www.youtube.com/@creator/live")
                self.assertEqual(str(caught.exception), reason)
                self.assertNotIn("secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

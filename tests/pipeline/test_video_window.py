import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from clip_factory.features.imports import window
from clip_factory.features.imports.video_link import VideoLinkImport
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"


class SeekInputTests(unittest.TestCase):
    def test_remote_media_is_verified_restricted_and_seeked_before_input(self) -> None:
        arguments = window._seek_input("https://cdn.example.test/video", 61_500, "https,tls,tcp")
        self.assertEqual(arguments[:2], ["-tls_verify", "1"])
        self.assertEqual(arguments[arguments.index("-protocol_whitelist") + 1], "https,tls,tcp")
        self.assertLess(arguments.index("-ss"), arguments.index("-i"))
        self.assertEqual(arguments[arguments.index("-ss") + 1], "61.500")
        self.assertNotIn("-request_size", arguments)

    def test_youtube_media_hosts_use_short_range_requests(self) -> None:
        arguments = window._seek_input("https://rr1.googlevideo.com/videoplayback", 0, "https")
        self.assertIn("-request_size", arguments)
        self.assertNotIn(
            "-request_size", window._seek_input("https://googlevideo.com.evil.test/x", 0, "https")
        )


class VideoWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.destination = Path(folder.name) / "window.mp4"
        self.recording = SimpleNamespace(
            media=SimpleNamespace(
                video_url="https://v.test/video", audio_url="https://v.test/audio"
            ),
            creator="Creator",
            duration_ms=600_000,
            channel_identity=None,
        )
        self.media = SimpleNamespace(has_audio=True, duration_ms=30_000)
        self.transfers: list[tuple[Any, ...]] = []
        self.heights: list[int] = []

        def resolve(url: str, *, max_height: int) -> Any:
            self.heights.append(max_height)
            return self.recording

        def transfer(*arguments: Any) -> None:
            self.transfers.append(arguments)
            self.destination.write_bytes(b"x" * 100)

        for name, replacement in (
            ("resolve_recording", resolve),
            ("transfer_window", transfer),
            ("inspect_media", lambda path: self.media),
        ):
            patcher = patch.object(window, name, side_effect=replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fetch(
        self, start_ms: int, end_ms: int | None, byte_limit: int = 1 << 20, max_height: Any = None
    ) -> Any:
        request = VideoLinkImport(
            url=URL, model="m", start_ms=start_ms, end_ms=end_ms, max_height=max_height
        )
        return window.fetch_video_window(request, self.destination, byte_limit)

    def test_a_window_is_fetched_with_its_credit(self) -> None:
        credit = self.fetch(60_000, 90_000)
        self.assertEqual(
            self.transfers[0][:4], ("https://v.test/video", "https://v.test/audio", 60_000, 30_000)
        )
        self.assertEqual((credit.creator, credit.original_url), ("Creator", URL))

    def test_an_open_window_is_capped_at_the_source_window_limit(self) -> None:
        self.media.duration_ms = SOURCE_WINDOW_MAX_MS
        self.fetch(0, None)
        self.assertEqual(self.transfers[0][3], SOURCE_WINDOW_MAX_MS - window.CONTAINER_PADDING_MS)

    def test_windows_outside_the_recording_are_refused_before_downloading(self) -> None:
        with self.assertRaisesRegex(ValueError, "outside the recording"):
            self.fetch(590_000, 620_000)
        self.assertEqual(self.transfers, [])

    def test_oversized_or_mismatched_media_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "byte limit"):
            self.fetch(60_000, 90_000, byte_limit=10)
        self.media.has_audio = False
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.fetch(60_000, 90_000)
        self.media.has_audio, self.media.duration_ms = True, 20_000
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.fetch(60_000, 90_000)

    def test_quality_picks_the_resolution_and_scales_the_byte_limit_by_picture_area(self) -> None:
        self.fetch(60_000, 90_000)
        self.fetch(60_000, 90_000, byte_limit=1_000_000, max_height=2160)
        self.assertEqual(self.heights, [1080, 2160])
        # A 4K picture has four times the pixels of 1080p, so it may take four times the bytes.
        self.assertEqual(self.transfers[1][5], 4_000_000)


if __name__ == "__main__":
    unittest.main()

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clip_factory.features.imports import VideoLinkImport, fetch_video_window
from clip_factory.features.imports.window import transfer_audio, transfer_window
from clip_factory.features.processing import inspect_media
from clip_factory.features.providers import (
    ProviderError,
    canonical_recording_url,
    resolve_recording,
)
from clip_factory.features.providers.probe import ProbeResult


class VideoLinkTests(unittest.TestCase):
    def test_twitch_recording_resolution_matches_requested_vod(self) -> None:
        url = "https://www.twitch.tv/videos/123"
        metadata = {
            "id": "v123",
            "duration": 180,
            "uploader": "Creator",
            "url": "https://d2nvs31859zcd8.cloudfront.net/public-vod/720p60/index-dvr.m3u8",
            "vcodec": "h264",
            "acodec": "aac",
        }
        with self.assertRaises(ValueError):
            resolve_recording(url, lambda _: ProbeResult({**metadata, "id": "v456"}))
        with self.assertRaises(ValueError):
            resolve_recording(url, lambda _: ProbeResult({**metadata, "is_live": True}))
        self.assertEqual(
            resolve_recording(url, lambda _: ProbeResult(metadata)).duration_ms, 180000
        )
        newer_vod = "https://d3stzm2eumvgb4.cloudfront.net/public-vod/720p60/index-dvr.m3u8"
        resolved = resolve_recording(url, lambda _: ProbeResult({**metadata, "url": newer_vod}))
        self.assertEqual(resolved.media.video_url, newer_vod)
        for host in ("unrelated.cloudfront.net", "sub.d2nvs31859zcd8.cloudfront.net"):
            with (
                self.subTest(host=host),
                self.assertRaisesRegex(ProviderError, "invalid_playback_host"),
            ):
                resolve_recording(
                    url,
                    lambda _, host=host: ProbeResult(
                        {**metadata, "url": f"https://{host}/index.m3u8"}
                    ),
                )

    def test_twitch_share_links_have_a_single_canonical_vod_url(self) -> None:
        canonical = "https://www.twitch.tv/videos/123"
        for link in (
            "https://m.twitch.tv/videos/123?t=1m",
            "https://www.twitch.tv/Some_Creator/video/123/",
            "https://twitch.tv/some_creator/v/123",
        ):
            with self.subTest(link=link):
                self.assertEqual(canonical_recording_url(link), canonical)
        for link in (
            "https://www.twitch.tv/some_creator",
            "https://clips.twitch.tv/SomeClip",
            "https://twitch.tv.example.org/videos/123",
            "https://m.twitch.tv:443/videos/123",
            "https://m.twitch.tv/creator/../videos/123",
        ):
            with self.subTest(link=link), self.assertRaises(ValueError):
                canonical_recording_url(link)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "Native media tools required"
    )
    def test_nonzero_hls_window_retrieves_requested_footage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            playlist = root / "recording.m3u8"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=red:s=64x64:r=10:d=2",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=blue:s=64x64:r=10:d=4",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=d=6",
                    "-filter_complex",
                    "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                    "-map",
                    "[v]",
                    "-map",
                    "2:a",
                    "-c:v",
                    "libx264",
                    "-g",
                    "10",
                    "-sc_threshold",
                    "0",
                    "-c:a",
                    "aac",
                    "-hls_time",
                    "1",
                    "-hls_list_size",
                    "0",
                    str(playlist),
                ],
                check=True,
                capture_output=True,
                timeout=20,
            )
            destination = root / "window.mp4"
            transfer_window(str(playlist), None, 3000, 1500, destination, 1024**2, protocols="file")
            media = inspect_media(destination)
            self.assertTrue(media.has_audio)
            self.assertLess(abs(media.duration_ms - 1500), 100)
            frame = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(destination),
                    "-frames:v",
                    "1",
                    "-pix_fmt",
                    "rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                check=True,
                capture_output=True,
                timeout=10,
            ).stdout
            self.assertGreater(frame[2], frame[0])

    def test_separate_hls_audio_starts_at_the_requested_time(self) -> None:
        # The tone starts at 4 s inside a 3 s segment, so starting at a segment edge would move it.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            picture = "color=black:s=160x90:r=10:d=12,drawbox=c=white:t=fill:enable='gte(t,4)'"
            tone = "aevalsrc='if(gte(t,4),0.5*sin(2*PI*440*t),0)':s=48000:d=12"
            hls = ["-hls_time", "3", "-hls_list_size", "0"]
            subprocess.run(
                ["ffmpeg", "-v", "error", "-nostdin"]
                + ["-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", tone]
                + ["-map", "0:v", "-c:v", "libx264", "-g", "30", *hls, str(root / "video.m3u8")]
                + ["-map", "1:a", "-c:a", "aac", *hls, str(root / "audio.m3u8")],
                check=True,
                capture_output=True,
                timeout=20,
            )
            video, audio = str(root / "video.m3u8"), str(root / "audio.m3u8")
            window, excerpt = root / "window.mp4", root / "excerpt.wav"
            with patch("clip_factory.features.imports.window._is_googlevideo", return_value=True):
                transfer_window(video, audio, 2000, 6000, window, 1024**2, protocols="file")
                transfer_audio(audio, 2000, 6000, excerpt, 1024**2, protocols="file")

            def detected(source: Path, *detector: str) -> str:
                return subprocess.run(
                    ["ffmpeg", "-nostdin", "-i", str(source), *detector, "-f", "null", "-"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=20,
                ).stderr

            def first_time(name: str, report: str) -> float:
                match = re.search(rf"{name}: ?([\d.]+)", report)
                assert match is not None
                return float(match[1])

            silence = ("-af", "silencedetect=n=-30dB:d=0.5")
            self.assertAlmostEqual(
                first_time("black_end", detected(window, "-vf", "blackdetect=d=0.5")), 2, delta=0.15
            )
            for source in (window, excerpt):
                self.assertAlmostEqual(
                    first_time("silence_end", detected(source, *silence)), 2, delta=0.15
                )
            self.assertLess(abs(inspect_media(window).duration_ms - 6000), 100)

    def test_rejects_end_after_recording_before_transfer(self) -> None:
        request = VideoLinkImport(
            url="https://youtu.be/iatsOnNoLiI", model="test", start_ms=1000, end_ms=6000
        )
        with (
            patch("clip_factory.features.imports.window.resolve_recording") as resolve,
            patch("clip_factory.features.imports.window.transfer_window") as transfer,
        ):
            resolve.return_value.duration_ms = 5000
            with self.assertRaisesRegex(ValueError, "outside"):
                fetch_video_window(request, Path("unused.mp4"), 1024**2)
            transfer.assert_not_called()

import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from clip_factory.features.processing import sample_frames


class FrameSamplingTests(unittest.TestCase):
    def sample_fixture(self, rate: int, duration_ms: int) -> list[dict[str, object]]:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "source.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=size=160x90:rate={rate}",
                    "-t",
                    str(duration_ms / 1000),
                    "-c:v",
                    "libx264",
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            with patch(
                "clip_factory.features.processing.evidence.subprocess.run", wraps=subprocess.run
            ) as run:
                frames = sample_frames(source, directory / "frames", duration_ms)
            probes = [call for call in run.call_args_list if call.args[0][0] == "ffprobe"]
            frame_scans = [call for call in probes if "-show_frames" in call.args[0]]
            self.assertLessEqual(len(probes), 2)
            self.assertLessEqual(len(frame_scans), 1)
            if rate == 30:
                self.assertEqual(frame_scans, [])
            for frame in frames:
                self.assertTrue(Path(str(frame["file"])).is_file())
            return frames

    def test_tail_after_final_frame_uses_actual_preceding_pts(self) -> None:
        frames = self.sample_fixture(rate=10, duration_ms=2000)
        self.assertEqual(len(frames), 12)
        tail = frames[-1]
        self.assertEqual(tail["requested_timestamp_ms"], 1917)
        self.assertEqual(tail["timestamp_ms"], 1900)
        self.assertEqual(Fraction(str(tail["selected_timestamp_seconds"])), Fraction(19, 10))
        self.assertEqual(tail["sampling_method"], "preceding-frame-fallback")

    def test_single_frame_source_records_zero_pts_instead_of_requested_time(self) -> None:
        frames = self.sample_fixture(rate=1, duration_ms=1000)
        self.assertEqual(len(frames), 12)
        self.assertTrue(all(frame["timestamp_ms"] == 0 for frame in frames))
        self.assertTrue(all(frame["requested_timestamp_ms"] > 0 for frame in frames))

    def test_normal_sampling_does_not_scan_video_frame_timestamps(self) -> None:
        frames = self.sample_fixture(rate=30, duration_ms=2000)
        self.assertTrue(all("sampling_method" not in frame for frame in frames))

    def test_non_grid_seek_records_decoded_pts_and_keeps_requested_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "source.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=10",
                    "-t",
                    "2",
                    "-c:v",
                    "libx264",
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            frames = sample_frames(source, directory / "frames", 2000)
            first = frames[0]
            self.assertEqual(first["requested_timestamp_ms"], 83)
            self.assertEqual(first["timestamp_ms"], 100)
            self.assertEqual(Fraction(str(first["selected_timestamp_seconds"])), Fraction(1, 10))
            reference = directory / "frame-at-100ms.jpg"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(source),
                    "-vf",
                    r"select=eq(n\,1),scale=960:-2",
                    "-frames:v",
                    "1",
                    str(reference),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(Path(str(first["file"])).read_bytes(), reference.read_bytes())

    def test_shifted_source_timestamps_are_normalized_to_observed_origin(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "shifted.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=10",
                    "-t",
                    "2",
                    "-c:v",
                    "libx264",
                    "-output_ts_offset",
                    "5",
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            frames = sample_frames(source, directory / "frames", 2000)
            self.assertEqual(frames[0]["requested_timestamp_ms"], 83)
            self.assertEqual(frames[0]["timestamp_ms"], 100)
            self.assertEqual(frames[-1]["timestamp_ms"], 1900)

    def test_variable_frame_rate_gaps_retain_actual_presentation_times(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "vfr.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=10:duration=2",
                    "-t",
                    "2",
                    "-vf",
                    r"select=eq(n\,0)+eq(n\,1)+eq(n\,4)+eq(n\,10)+eq(n\,15)",
                    "-fps_mode",
                    "vfr",
                    "-c:v",
                    "libx264",
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            frames = sample_frames(source, directory / "frames", 1600)
            actual_timestamps = {0, 100, 400, 1000, 1500}
            self.assertTrue(all(frame["timestamp_ms"] in actual_timestamps for frame in frames))
            gap_sample = frames[1]
            self.assertEqual(gap_sample["requested_timestamp_ms"], 200)
            self.assertEqual(gap_sample["timestamp_ms"], 400)
            self.assertEqual(len(frames), 12)

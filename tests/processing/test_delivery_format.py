import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from clip_factory.features.processing import FFmpegRenderer, Transcript, inspect_media
from clip_factory.features.processing.conform import conform_source
from clip_factory.features.processing.evidence import Word

SOURCE_SECONDS = "3"
HDR_SOURCE_FILTER = (
    "zscale=tin=bt709:pin=bt709:min=bt709:rin=tv:t=smpte2084:p=bt2020:m=bt2020nc:r=tv:npl=100,"
    "format=yuv420p10le"
)


def make_source(path: Path, *, hdr: bool = False, quiet: bool = False) -> None:
    tone = "sine=frequency=330:sample_rate=44100" + (",volume=-30dB" if quiet else "")
    picture = (
        ["-vf", HDR_SOURCE_FILTER, "-c:v", "libx265", "-x265-params", "log-level=error"]
        + ["-color_trc", "smpte2084", "-color_primaries", "bt2020", "-colorspace", "bt2020nc"]
        if hdr
        else ["-c:v", "libx264"]
    )
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25"]
        + ["-f", "lavfi", "-i", tone, "-t", SOURCE_SECONDS, *picture, "-c:a", "aac", str(path)],
        check=True,
        capture_output=True,
        timeout=60,
    )


def streams(path: Path) -> dict[str, dict[str, str]]:
    report = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return {stream["codec_type"]: stream for stream in json.loads(report.stdout)["streams"]}


def integrated_loudness(path: Path) -> float:
    report = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "ebur128",
            "-f",
            "null",
            "-",
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    ).stderr
    summary = report[report.rindex("Integrated loudness:") :]
    return float(summary.split("I:")[1].split("LUFS")[0])


class DeliveryFormatTests(unittest.TestCase):
    """A Short is 1080x1920 H.264 at a constant 30 fps, 8-bit SDR tagged BT.709, with 48 kHz audio
    normalised to about -16 LUFS."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.transcript = Transcript(
            source_digest="fixture",
            producer="fixture",
            words=[Word(text="ready", start_ms=0, end_ms=600)],
        )

    def render(self, source: Path, name: str) -> Path:
        return FFmpegRenderer().render(
            source, self.transcript, 0, 2000, "Delivery check", "fill", self.root / name
        )

    def test_render_is_sdr_bt709_at_constant_frame_rate_with_48k_normalised_audio(self) -> None:
        source = self.root / "source.mp4"
        make_source(source)

        clip = self.render(source, "sdr")

        found = streams(clip)
        self.assertEqual(found["video"]["pix_fmt"], "yuv420p")
        self.assertEqual(found["video"]["r_frame_rate"], "30/1")
        self.assertEqual(found["video"]["color_transfer"], "bt709")
        self.assertEqual(found["video"]["color_primaries"], "bt709")
        self.assertEqual(found["audio"]["sample_rate"], "48000")
        self.assertAlmostEqual(integrated_loudness(clip), -16, delta=1)

    def test_hdr_source_is_detected_and_tone_mapped_to_sdr(self) -> None:
        source = self.root / "hdr.mp4"
        make_source(source, hdr=True)
        self.assertTrue(inspect_media(source).hdr)

        found = streams(self.render(source, "hdr"))

        self.assertEqual(found["video"]["pix_fmt"], "yuv420p")
        self.assertEqual(found["video"]["color_transfer"], "bt709")

    def test_near_silence_keeps_its_level_instead_of_having_its_noise_raised(self) -> None:
        source = self.root / "quiet.mp4"
        make_source(source, quiet=True)

        clip = self.render(source, "quiet")

        self.assertLess(integrated_loudness(clip), -40)
        self.assertEqual(streams(clip)["audio"]["sample_rate"], "48000")

    def test_conforming_refuses_a_graph_that_reads_the_source_twice(self) -> None:
        with self.assertRaises(ValueError):
            conform_source("[0:v]scale=10:10[a];[0:v]null[b]", ("fps=30",))

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

import cv2
from pydantic import ValidationError

from clip_factory.features.processing import (
    CUSTOM_LAYOUT,
    CustomLayoutSpec,
    FFmpegRenderer,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
    Transcript,
    Word,
    custom_layout_id,
    render_layout_still,
    validate_render,
)
from clip_factory.features.processing.captions import build_captions
from clip_factory.features.processing.layout_preview import SAMPLE_FRAME, SAMPLE_FRAME_WEBCAM

SOURCE_WIDTH, SOURCE_HEIGHT = 320, 180
CLIP_MS = 2000
# A channel counts as present above this level and absent below the low one, in 0-255 BGR.
HIGH, LOW = 180, 90


def spec(**changes: Any) -> CustomLayoutSpec:
    data: dict[str, Any] = {
        "background": {"kind": "color", "color": "#00ff00"},
        "panels": [
            {"source": "webcam", "frame": {"x": 0, "y": 0, "width": 1080, "height": 600}},
            {
                "source": "region",
                "region": {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5},
                "frame": {"x": 90, "y": 700, "width": 900, "height": 500},
                "fit": "contain",
                "border": {"width": 8, "color": "#ffffff"},
            },
        ],
        "band": {"y": 1300, "height": 120, "color": "#101010"},
        "captions": {"centre_y": 1600},
    }
    data.update(changes)
    return CustomLayoutSpec.model_validate(data)


class CustomLayoutValidationTests(unittest.TestCase):
    def test_a_complete_layout_is_accepted_and_knows_it_needs_the_webcam(self) -> None:
        layout = spec()
        self.assertTrue(layout.uses_webcam)
        self.assertTrue(layout.band is not None and layout.band.dark)
        self.assertFalse(
            spec(
                panels=[
                    {"source": "gameplay", "frame": {"x": 0, "y": 0, "width": 1080, "height": 1920}}
                ]
            ).uses_webcam
        )

    def test_panels_must_stay_on_the_canvas_in_even_pixels(self) -> None:
        for frame in (
            {"x": 100, "y": 0, "width": 1000, "height": 600},
            {"x": 1, "y": 0, "width": 200, "height": 200},
            {"x": 0, "y": 0, "width": 32, "height": 200},
        ):
            with self.assertRaises(ValidationError):
                spec(panels=[{"source": "gameplay", "frame": frame}])

    def test_sources_colours_and_counts_are_checked(self) -> None:
        gameplay = {"source": "gameplay", "frame": {"x": 0, "y": 0, "width": 200, "height": 200}}
        invalid = [
            {"panels": []},
            {"panels": [gameplay] * 5},
            {"panels": [{**gameplay, "source": "region"}]},
            {"panels": [{**gameplay, "region": {"x": 0, "y": 0, "width": 0.5, "height": 0.5}}]},
            {
                "panels": [
                    {
                        **gameplay,
                        "source": "region",
                        "region": {"x": 0, "y": 0, "width": 0.01, "height": 0.5},
                    }
                ]
            },
            {"background": {"kind": "color"}},
            {"background": {"kind": "blur", "color": "#000000"}},
            {"background": {"kind": "color", "color": "red"}},
            {"band": {"y": 1900, "height": 120, "color": "#ffffff"}},
            {"captions": {"centre_y": 1900}},
        ]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                spec(**changes)

    def test_custom_preferences_name_their_layout(self) -> None:
        self.assertEqual(custom_layout_id("custom:abc"), "abc")
        self.assertIsNone(custom_layout_id("custom:"))
        self.assertIsNone(custom_layout_id("stack"))

    def test_captions_follow_the_layout_line_and_title_sits_in_a_dark_band_in_white(self) -> None:
        words = [Word(text="hello", start_ms=100, end_ms=400)]
        captions = build_captions(words, 0, CLIP_MS, "Big moment", CUSTOM_LAYOUT, spec())
        self.assertIn("\\pos(540,1600)", captions)
        moved = spec(captions={"centre_y": 900, "centre_x": 300})
        self.assertIn("\\pos(300,900)", build_captions(words, 0, CLIP_MS, "", CUSTOM_LAYOUT, moved))
        with self.assertRaises(ValidationError):
            spec(captions={"centre_y": 900, "centre_x": 1000})
        self.assertIn(r"Band,,0,0,0,,{\pos(540,1360)}Big moment", captions)
        self.assertIn("Style: Band,Archivo Black,58,&H00FFFFFF,", captions)


class CustomLayoutRenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source.mp4"
        # Blue gameplay with a red webcam in the top-left corner and a yellow minimap in the bottom-right.
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                (
                    f"color=c=blue:s={SOURCE_WIDTH}x{SOURCE_HEIGHT}:r=30,drawbox=x=0:y=0:w=80:h=90:color=red:t=fill,"
                    "drawbox=x=160:y=90:w=160:h=90:color=yellow:t=fill"
                ),
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=16000",
                "-t",
                "2",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                str(self.source),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        with self.source.open("rb") as incoming:
            digest = hashlib.file_digest(incoming, "sha256").hexdigest()
        self.plan = FramingPlan(
            source_digest=digest,
            source_width=SOURCE_WIDTH,
            source_height=SOURCE_HEIGHT,
            supported=True,
            webcam_rect=NormalizedRectangle(x=0.0, y=0.0, width=0.25, height=0.5),
            confidence=1.0,
            support_count=4,
            sample_count=4,
            evidence=[
                FramingEvidence(
                    frame_id=f"frame-{i}",
                    timestamp_ms=i * 500,
                    face=NormalizedRectangle(x=0.04, y=0.05, width=0.05, height=0.1),
                    observation="single_edge_face",
                )
                for i in range(4)
            ],
            reason="Deterministic geometry fixture, not a real face-detection result",
        )
        self.transcript = Transcript(source_digest=digest, producer="fixture", words=[])

    def frame(self, clip: Path) -> Any:
        image = self.root / "frame.png"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                "0.5",
                "-i",
                str(clip),
                "-frames:v",
                "1",
                str(image),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        pixels = cv2.imread(str(image))
        self.assertIsNotNone(pixels)
        return pixels

    def test_webcam_region_border_band_and_background_land_where_the_layout_puts_them(self) -> None:
        clip = FFmpegRenderer().render(
            self.source,
            self.transcript,
            0,
            CLIP_MS,
            "",
            CUSTOM_LAYOUT,
            self.root / "render",
            framing=self.plan,
            layout_spec=spec(),
        )
        validate_render(clip, CLIP_MS)
        pixels = self.frame(clip)
        blue, green, red = (int(channel) for channel in pixels[300, 540])
        self.assertTrue(red > HIGH and green < LOW and blue < LOW, "webcam panel is red")
        blue, green, red = (int(channel) for channel in pixels[950, 540])
        self.assertTrue(red > HIGH and green > HIGH and blue < LOW, "minimap region is yellow")
        self.assertTrue(all(int(channel) > HIGH for channel in pixels[696, 540]), "border is white")
        self.assertTrue(all(int(channel) < LOW for channel in pixels[1360, 540]), "band is dark")
        blue, green, red = (int(channel) for channel in pixels[1800, 540])
        self.assertTrue(green > HIGH and red < LOW and blue < LOW, "background is green")

    def test_a_webcam_layout_needs_supported_framing_and_a_matching_spec(self) -> None:
        with self.assertRaisesRegex(ValueError, "supported webcam"):
            FFmpegRenderer().render(
                self.source,
                self.transcript,
                0,
                CLIP_MS,
                "",
                CUSTOM_LAYOUT,
                self.root / "missing",
                layout_spec=spec(),
            )
        with self.assertRaisesRegex(ValueError, "Unsupported render"):
            FFmpegRenderer().render(
                self.source,
                self.transcript,
                0,
                CLIP_MS,
                "",
                CUSTOM_LAYOUT,
                self.root / "no-spec",
                framing=self.plan,
            )
        with self.assertRaisesRegex(ValueError, "Unsupported render"):
            FFmpegRenderer().render(
                self.source,
                self.transcript,
                0,
                CLIP_MS,
                "",
                "fill",
                self.root / "spec-on-builtin",
                layout_spec=spec(),
            )

    def test_preview_still_uses_the_webcam_box_given_or_a_placeholder(self) -> None:
        with_box = render_layout_still(
            spec(),
            self.root / "box.png",
            source=self.source,
            webcam=NormalizedRectangle(x=0.0, y=0.0, width=0.25, height=0.5),
            at_ms=500,
        )
        pixels = cv2.imread(str(with_box))
        self.assertEqual(pixels.shape[:2], (1920, 1080))
        blue, green, red = (int(channel) for channel in pixels[300, 540])
        self.assertTrue(
            red > HIGH and green < LOW and blue < LOW, "webcam panel shows the given box"
        )

        no_box = cv2.imread(
            str(render_layout_still(spec(), self.root / "no-box.png", source=self.source))
        )
        self.assertTrue(
            all(
                abs(int(channel) - 0x3A) < 12 or abs(int(channel) - 0x40) < 12
                for channel in no_box[300, 540]
            ),
            "webcam panel is a neutral placeholder without a box",
        )

        # Without footage the sample frame stands in, and its camera fills the webcam panel.
        sample = render_layout_still(spec(), self.root / "sample.png")
        card = cv2.imread(str(sample))
        self.assertEqual(card.shape[:2], (1920, 1080))
        frame = cv2.imread(str(SAMPLE_FRAME))
        camera_centre = frame[
            round((SAMPLE_FRAME_WEBCAM.y + SAMPLE_FRAME_WEBCAM.height / 2) * frame.shape[0]),
            round((SAMPLE_FRAME_WEBCAM.x + SAMPLE_FRAME_WEBCAM.width / 2) * frame.shape[1]),
        ]
        self.assertTrue(
            all(
                abs(int(shown) - int(expected)) < 24
                for shown, expected in zip(card[300, 540], camera_centre, strict=True)
            ),
            "webcam panel shows the sample frame's camera",
        )


if __name__ == "__main__":
    unittest.main()

import re
import struct
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from clip_factory.features.layouts import register_layout_routes
from clip_factory.features.processing import CLIP_FONTS, CustomLayoutSpec
from clip_factory.features.processing.captions import build_captions, fit_band_title
from clip_factory.features.processing.custom_layouts import (
    MINIMUM_TITLE_SIZE,
    Typography,
    custom_preview_filter,
)
from clip_factory.features.processing.evidence import Word
from clip_factory.features.processing.fonts import install_fonts
from clip_factory.features.processing.layouts import CAPTIONS_FILTER, render_filter

NAME_FAMILY = 1


def family_name(path: Path) -> str:
    """The font's family from its OpenType name table, read without a font library."""
    data = path.read_bytes()
    tables = struct.unpack(">H", data[4:6])[0]
    for index in range(tables):
        tag, _, offset, _ = struct.unpack(">4sLLL", data[12 + 16 * index : 28 + 16 * index])
        if tag != b"name":
            continue
        _, count, strings = struct.unpack(">HHH", data[offset : offset + 6])
        for record in range(count):
            platform, _, _, name_id, length, start = struct.unpack(
                ">HHHHHH", data[offset + 6 + 12 * record : offset + 18 + 12 * record]
            )
            if name_id == NAME_FAMILY and platform == 3:
                raw = data[offset + strings + start : offset + strings + start + length]
                return raw.decode("utf-16-be")
    raise AssertionError(f"No family name in {path}")


def spec(**typography: object) -> CustomLayoutSpec:
    return CustomLayoutSpec.model_validate(
        {
            "background": {"kind": "blur"},
            "panels": [
                {"source": "gameplay", "frame": {"x": 0, "y": 0, "width": 1080, "height": 1920}}
            ],
            "band": {"y": 600, "height": 120, "color": "#101010"},
            "captions": {"centre_y": 1500},
            **({"typography": typography} if typography else {}),
        }
    )


class BundledFontTests(unittest.TestCase):
    def test_every_font_ships_with_its_license_and_the_family_libass_matches(self) -> None:
        for font in CLIP_FONTS.values():
            self.assertTrue(font.path.is_file(), font.id)
            self.assertIn(
                "SIL OPEN FONT LICENSE",
                (font.path.parent / "OFL.txt").read_text(encoding="utf-8").upper(),
            )
            self.assertEqual(family_name(font.path), font.family)
            self.assertNotIn(",", font.family)

    def test_renders_load_fonts_from_beside_the_captions(self) -> None:
        self.assertIn("fontsdir=fonts", CAPTIONS_FILTER)
        self.assertIn(CAPTIONS_FILTER, render_filter("fill", Path("unused.mp4"), None))
        self.assertIn(CAPTIONS_FILTER, custom_preview_filter(spec(), 1920, 1080, None))
        with tempfile.TemporaryDirectory() as folder:
            install_fonts(Path(folder), {"anton", "bangers"})
            self.assertEqual(
                sorted(path.name for path in (Path(folder) / "fonts").iterdir()),
                ["Anton-Regular.ttf", "Bangers-Regular.ttf"],
            )


class TypographyTests(unittest.TestCase):
    def test_layouts_saved_before_fonts_keep_rendering_with_the_defaults(self) -> None:
        self.assertEqual(spec().typography, Typography())
        self.assertNotIn("Arial", build_captions([], 0, 1000, "Title", "custom", spec()))
        self.assertIn("Style: Spoken,Archivo Black,84,", build_captions([], 0, 1000, "", "fill"))

    def test_fonts_and_sizes_are_validated(self) -> None:
        for bad in (
            {"title": {"font": "Comic Sans", "size": 60}},
            {"title": {"font": "anton", "size": 10}},
            {"captions": {"font": "anton", "size": 400}},
            {"title": {"font": "anton,Arial", "size": 60}},
        ):
            with self.assertRaises(ValidationError):
                spec(**bad)

    def test_title_and_captions_use_their_own_fonts(self) -> None:
        captions = build_captions(
            [Word(text="go", start_ms=0, end_ms=300)],
            0,
            1000,
            "Title",
            "custom",
            spec(title={"font": "anton", "size": 70}, captions={"font": "bangers", "size": 100}),
        )
        self.assertIn("Style: Spoken,Bangers,100,", captions)
        self.assertIn("Style: Band,Anton,70,", captions)

    def test_long_titles_shrink_then_cut_short_to_stay_in_the_band(self) -> None:
        typography = Typography.model_validate({"title": {"font": "rubik-mono-one", "size": 80}})
        lines, size = fit_band_title("A fairly long title for a band", typography, 300)
        self.assertLess(size, 80)
        self.assertLessEqual(len(lines) * size * 1.15, 300 * 0.9)
        lines, size = fit_band_title(" ".join(["overflowing"] * 30), typography, 40)
        self.assertEqual(size, MINIMUM_TITLE_SIZE)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].endswith("…"))

    def test_a_long_caption_group_shrinks_to_one_line(self) -> None:
        words = [
            Word(text=text, start_ms=index * 300, end_ms=index * 300 + 300)
            for index, text in enumerate(("unbelievable", "extraordinary", "acceleration"))
        ]
        captions = build_captions(
            words, 0, 2000, "", "custom", spec(captions={"font": "rubik-mono-one", "size": 120})
        )
        spoken = [line for line in captions.splitlines() if ",Spoken," in line]
        # A size override is \fs and a number; \fscx is the group's pop animation.
        size_override = re.compile(r"\\fs\d")
        self.assertTrue(all(size_override.search(line) for line in spoken))
        short = build_captions(
            words[:1], 0, 2000, "", "custom", spec(captions={"font": "bebas-neue", "size": 84})
        )
        self.assertIsNone(
            size_override.search(next(line for line in short.splitlines() if ",Spoken," in line))
        )


class FontRouteTests(unittest.TestCase):
    def test_fonts_are_listed_and_served_by_id_only(self) -> None:
        app = FastAPI()

        @app.exception_handler(LookupError)
        async def missing(request: object, error: LookupError) -> object:
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": "missing"}, status_code=404)

        register_layout_routes(
            app, unittest.mock.Mock(), lambda value: value, lambda scan: (None, None)
        )
        client = TestClient(app)
        listing = client.get("/v1/layouts/fonts").json()
        self.assertEqual(listing["default"], "archivo-black")
        self.assertEqual(len(listing["fonts"]), len(CLIP_FONTS))
        served = client.get("/v1/layouts/fonts/anton")
        self.assertEqual(served.headers["content-type"], "font/ttf")
        self.assertEqual(served.content, CLIP_FONTS["anton"].path.read_bytes())
        self.assertEqual(client.get("/v1/layouts/fonts/..%2F..%2Fsecrets").status_code, 404)
        self.assertEqual(client.get("/v1/layouts/fonts/arial").status_code, 404)


if __name__ == "__main__":
    unittest.main()

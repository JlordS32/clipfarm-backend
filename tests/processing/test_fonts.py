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
from clip_factory.features.processing import CLIP_FONTS, CustomLayoutSpec, FontLibrary, FontRejected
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


class TextStyleTests(unittest.TestCase):
    def test_colour_stroke_shadow_weight_spacing_and_case_reach_the_styles(self) -> None:
        captions = build_captions(
            [Word(text="Go", start_ms=0, end_ms=300)],
            0,
            1000,
            "My Title",
            "custom",
            spec(
                title={
                    "font": "anton",
                    "size": 70,
                    "color": "#FF0000",
                    "italic": True,
                    "bold": False,
                    "case": "upper",
                    "align": "left",
                    "stroke_width": 4,
                    "stroke_color": "#00FF00",
                },
                captions={
                    "color": "#112233",
                    "highlight": "#0000FF",
                    "opacity": 50,
                    "letter_spacing": 5,
                    "case": "lower",
                    "shadow_offset": 0,
                },
            ),
        )
        band = next(line for line in captions.splitlines() if line.startswith("Style: Band"))
        # ASS colours are &HAABBGGRR: red text with a green outline, not bold, italic, middle left.
        self.assertEqual(
            band,
            "Style: Band,Anton,70,&H000000FF,&H000000FF,&H0000FF00,&H63000000,0,-1,0,0,100,100,0,0,1,4,0,4,60,60,0,1",
        )
        spoken = next(line for line in captions.splitlines() if line.startswith("Style: Spoken"))
        self.assertIn(",&H80332211,", spoken)
        self.assertIn(",100,100,5,0,1,7,0,5,", spoken)
        event = next(line for line in captions.splitlines() if ",Spoken," in line)
        self.assertIn("{\\c&HFF0000&}go{\\c&H332211&}", event)
        title = next(line for line in captions.splitlines() if ",Band," in line)
        self.assertIn("\\pos(60,660)", title)
        self.assertIn("MY TITLE", title)

    def test_a_layout_without_styling_keeps_todays_look(self) -> None:
        captions = build_captions([], 0, 1000, "Title", "custom", spec())
        self.assertIn(
            "Style: Spoken,Archivo Black,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H63000000,-1,0,0,0,100,100,0,0,1,7,3,5,130,130,0,1",
            captions,
        )
        # The dark band of the sample spec gets white text, as before.
        self.assertIn("Style: Band,Archivo Black,58,&H00FFFFFF,", captions)

    def test_styles_are_bounded(self) -> None:
        for bad in (
            {"captions": {"color": "red"}},
            {"captions": {"opacity": 150}},
            {"title": {"stroke_width": 40}},
            {"title": {"letter_spacing": 200}},
            {"title": {"align": "justify"}},
        ):
            with self.assertRaises(ValidationError):
                spec(**bad)


class FontLibraryTests(unittest.TestCase):
    def test_an_uploaded_font_is_measured_kept_and_installed_for_renders(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            library = FontLibrary(Path(folder))
            font = library.add(CLIP_FONTS["bangers"].path.read_bytes())
            self.assertTrue(font.id.startswith("custom-"))
            self.assertEqual(font.family, "Bangers")
            self.assertAlmostEqual(font.mixed_width, CLIP_FONTS["bangers"].mixed_width, places=1)
            self.assertEqual(library.add(font.path.read_bytes()).id, font.id)
            self.assertIn(font.id, [item.id for item in library.fonts()])
            captions = build_captions(
                [], 0, 1000, "T", "custom", spec(title={"font": font.id}), library
            )
            self.assertIn("Style: Band,Bangers,", captions)
            render = Path(folder) / "render"
            library.install(render, {font.id})
            self.assertEqual([path.name for path in (render / "fonts").iterdir()], [font.path.name])
            library.remove(font.id)
            self.assertFalse(library.exists(font.id))
            # A deleted font renders in the default font rather than failing the clip.
            self.assertEqual(library.get(font.id).id, "archivo-black")

    def test_files_that_are_not_fonts_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            library = FontLibrary(Path(folder))
            for data in (b"", b"not a font at all", b"\x00\x01\x00\x00" + b"broken" * 10):
                with self.assertRaises(FontRejected):
                    library.add(data)
            self.assertEqual(list(Path(folder).glob("*.json")), [])
            with self.assertRaises(FontRejected):
                FontLibrary().add(CLIP_FONTS["anton"].path.read_bytes())


class FontRouteTests(unittest.TestCase):
    def client(self, folder: Path | None = None, layouts: object = None) -> TestClient:
        app = FastAPI()

        @app.exception_handler(LookupError)
        async def missing(request: object, error: LookupError) -> object:
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": "missing"}, status_code=404)

        @app.exception_handler(ValueError)
        async def refused(request: object, error: ValueError) -> object:
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": str(error)}, status_code=409)

        register_layout_routes(
            app,
            layouts or unittest.mock.Mock(),
            lambda value: value,
            lambda scan: (None, None),
            FontLibrary(folder),
        )
        return TestClient(app)

    def test_an_owner_uploads_uses_and_deletes_a_font(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            layouts = unittest.mock.Mock()
            layouts.list.return_value = []
            client = self.client(Path(folder), layouts)
            uploaded = client.post(
                "/v1/layouts/fonts", content=CLIP_FONTS["titan-one"].path.read_bytes()
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.text)
            font_id = uploaded.json()["id"]
            self.assertEqual(uploaded.json(), {"id": font_id, "name": "Titan One", "custom": True})
            self.assertEqual(client.get(f"/v1/layouts/fonts/{font_id}").status_code, 200)
            self.assertEqual(client.post("/v1/layouts/fonts", content=b"nope").status_code, 409)
            layouts.list.return_value = [
                {"name": "Big text", "spec": spec(title={"font": font_id}).model_dump()}
            ]
            refused = client.delete(f"/v1/layouts/fonts/{font_id}")
            self.assertEqual(refused.status_code, 409)
            self.assertIn("Big text", refused.json()["detail"])
            layouts.list.return_value = []
            self.assertEqual(client.delete(f"/v1/layouts/fonts/{font_id}").status_code, 200)
            saved = client.post(
                "/v1/layouts",
                json={"name": "Gone", "spec": spec(title={"font": font_id}).model_dump()},
            )
            self.assertEqual(saved.status_code, 409)

    def test_fonts_are_listed_and_served_by_id_only(self) -> None:
        client = self.client()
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

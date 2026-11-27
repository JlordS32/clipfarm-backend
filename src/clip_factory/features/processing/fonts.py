"""The fonts clip text can use: bundled display fonts, plus fonts the owner uploaded to this computer.

Each bundled font is a static TrueType file under SIL Open Font License 1.1, from github.com/google/fonts, with its
license beside it in fonts/<folder>/OFL.txt. The family is the font's internal name, which libass matches.
Widths are average glyph advances as a share of the em: `mixed` over mixed-case English text with digits and
spaces, `upper` over the same in capitals. They size text to fit without loading the font at render time.

Uploaded fonts are kept in the owner's font folder as `<id>.<ttf|otf>` with a `<id>.json` record of the same
measurements, taken once with fontTools when the file is added.
"""

import hashlib
import io
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

BUILT_IN_FONT_IDS = (
    "archivo-black",
    "anton",
    "bebas-neue",
    "bangers",
    "titan-one",
    "russo-one",
    "alfa-slab-one",
    "rubik-mono-one",
)
FontId = str
# A bundled font's ID, or an uploaded one named after its file's digest.
FONT_ID_PATTERN = r"^(?:archivo-black|anton|bebas-neue|bangers|titan-one|russo-one|alfa-slab-one|rubik-mono-one|custom-[0-9a-f]{12})$"
FONTS_DIRECTORY = Path(__file__).parent / "fonts"
# The folder libass reads fonts from, beside captions.ass in a render's working directory.
RENDER_FONTS_FOLDER = "fonts"
DEFAULT_FONT: FontId = "archivo-black"
CUSTOM_FONT_PREFIX = "custom-"
MAXIMUM_FONT_BYTES = 8 * 1024 * 1024
MAXIMUM_CUSTOM_FONTS = 40
FONT_SUFFIXES = {b"\x00\x01\x00\x00": ".ttf", b"true": ".ttf", b"OTTO": ".otf"}
# A family name goes into a subtitle style line, so it may hold no comma, brace or backslash.
SAFE_FAMILY = re.compile(r"^[A-Za-z0-9 _.'&+-]{1,64}$")
# The texts widths are measured over, as for the bundled fonts.
MIXED_SAMPLE = "The quick brown fox jumps over the lazy dog 0123456789"
DIGEST_CHARACTERS = 12


class FontRejected(ValueError):
    """An uploaded file is not a font ClipFarm can render with. The message is safe to show the owner."""


@dataclass(frozen=True)
class ClipFont:
    id: FontId
    family: str
    path: Path
    mixed_width: float
    upper_width: float
    custom: bool = False


def _bundled(
    font_id: str, family: str, folder: str, file: str, mixed: float, upper: float
) -> ClipFont:
    return ClipFont(font_id, family, FONTS_DIRECTORY / folder / file, mixed, upper)


CLIP_FONTS: dict[str, ClipFont] = {
    font.id: font
    for font in (
        _bundled(
            "archivo-black",
            "Archivo Black",
            "archivoblack",
            "ArchivoBlack-Regular.ttf",
            0.607,
            0.675,
        ),
        _bundled("anton", "Anton", "anton", "Anton-Regular.ttf", 0.421, 0.428),
        _bundled("bebas-neue", "Bebas Neue", "bebasneue", "BebasNeue-Regular.ttf", 0.349, 0.350),
        _bundled("bangers", "Bangers", "bangers", "Bangers-Regular.ttf", 0.383, 0.384),
        _bundled("titan-one", "Titan One", "titanone", "TitanOne-Regular.ttf", 0.570, 0.591),
        _bundled("russo-one", "Russo One", "russoone", "RussoOne-Regular.ttf", 0.555, 0.602),
        _bundled(
            "alfa-slab-one", "Alfa Slab One", "alfaslabone", "AlfaSlabOne-Regular.ttf", 0.600, 0.672
        ),
        _bundled(
            "rubik-mono-one",
            "Rubik Mono One",
            "rubikmonoone",
            "RubikMonoOne-Regular.ttf",
            0.850,
            0.850,
        ),
    )
}


def _measure(data: bytes) -> tuple[str, float, float]:
    """The family name libass matches and the average advance widths, read from the font file."""
    from fontTools.ttLib import TTFont, TTLibError  # type: ignore[import-untyped]

    try:
        font = TTFont(io.BytesIO(data), lazy=True)
        names = font["name"]
        family = names.getDebugName(16) or names.getDebugName(1)
        units = font["head"].unitsPerEm
        cmap = font.getBestCmap() or {}
        advances = font["hmtx"].metrics
    except (TTLibError, KeyError, AttributeError, ValueError, OSError):
        raise FontRejected(
            "This file isn't a font ClipFarm can use. Upload a .ttf or .otf file"
        ) from None

    def average(text: str) -> float:
        widths = [advances[cmap[ord(char)]][0] for char in text if ord(char) in cmap]
        if len(widths) < len(text) // 2:
            raise FontRejected("This font has no Latin letters, so captions can't be set in it")
        return round(float(sum(widths)) / len(widths) / float(units), 3)

    family = (family or "").strip()
    if not SAFE_FAMILY.fullmatch(family):
        raise FontRejected("This font's name has characters ClipFarm can't use")
    return family, average(MIXED_SAMPLE), average(MIXED_SAMPLE.upper())


class FontLibrary:
    """Bundled fonts plus the owner's uploads in one folder. Without a folder only bundled fonts exist."""

    def __init__(self, folder: Path | None = None) -> None:
        self.folder = folder

    def get(self, font_id: str) -> ClipFont:
        """The font for an ID. An uploaded font that was since deleted renders in the default font."""
        if font_id in CLIP_FONTS:
            return CLIP_FONTS[font_id]
        found = self._custom(font_id)
        return found if found is not None else CLIP_FONTS[DEFAULT_FONT]

    def exists(self, font_id: str) -> bool:
        return font_id in CLIP_FONTS or self._custom(font_id) is not None

    def fonts(self) -> list[ClipFont]:
        custom: list[ClipFont] = []
        if self.folder is not None and self.folder.is_dir():
            for record in sorted(self.folder.glob(f"{CUSTOM_FONT_PREFIX}*.json")):
                found = self._custom(record.stem)
                if found is not None:
                    custom.append(found)
        return [*CLIP_FONTS.values(), *sorted(custom, key=lambda font: font.family.lower())]

    def add(self, data: bytes) -> ClipFont:
        if self.folder is None:
            raise FontRejected("Uploaded fonts aren't available on this install")
        if not data or len(data) > MAXIMUM_FONT_BYTES:
            raise FontRejected("Upload a font file up to 8 MB")
        suffix = FONT_SUFFIXES.get(data[:4])
        if suffix is None:
            raise FontRejected("Upload a single .ttf or .otf font file")
        font_id = CUSTOM_FONT_PREFIX + hashlib.sha256(data).hexdigest()[:DIGEST_CHARACTERS]
        existing = self._custom(font_id)
        if existing is not None:
            return existing
        if len(self.fonts()) - len(CLIP_FONTS) >= MAXIMUM_CUSTOM_FONTS:
            raise FontRejected("You've reached the font limit. Delete one to add another")
        family, mixed, upper = _measure(data)
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{font_id}{suffix}"
        path.write_bytes(data)
        record = {"family": family, "file": path.name, "mixed_width": mixed, "upper_width": upper}
        # The record is written last, so a font only exists once both files are complete.
        (self.folder / f"{font_id}.json").write_text(json.dumps(record), encoding="utf-8")
        found = self._custom(font_id)
        assert found is not None
        return found

    def remove(self, font_id: str) -> None:
        found = self._custom(font_id)
        if found is None or self.folder is None:
            raise LookupError("Font not found")
        (self.folder / f"{font_id}.json").unlink(missing_ok=True)
        found.path.unlink(missing_ok=True)

    def install(self, directory: Path, font_ids: set[str]) -> None:
        """Copy the fonts a render uses next to its captions, so libass never falls back to a system font."""
        target = directory / RENDER_FONTS_FOLDER
        target.mkdir(parents=True, exist_ok=True)
        for font_id in font_ids:
            font = self.get(font_id)
            shutil.copyfile(font.path, target / font.path.name)

    def _custom(self, font_id: str) -> ClipFont | None:
        if (
            self.folder is None
            or not font_id.startswith(CUSTOM_FONT_PREFIX)
            or not re.fullmatch(FONT_ID_PATTERN, font_id)
        ):
            return None
        try:
            record = json.loads((self.folder / f"{font_id}.json").read_text(encoding="utf-8"))
            path = self.folder / str(record["file"])
            if not path.is_file() or path.parent != self.folder:
                return None
            return ClipFont(
                font_id,
                str(record["family"]),
                path,
                float(record["mixed_width"]),
                float(record["upper_width"]),
                custom=True,
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None


BUNDLED_FONTS = FontLibrary()


def install_fonts(directory: Path, font_ids: set[str]) -> None:
    BUNDLED_FONTS.install(directory, font_ids)


def font_summary(font: ClipFont) -> dict[str, object]:
    return {"id": font.id, "name": font.family, "custom": font.custom}

"""The display fonts clips can use, bundled so every machine renders text the same way.

Each font is a static TrueType file under SIL Open Font License 1.1, from github.com/google/fonts, with its
license beside it in fonts/<folder>/OFL.txt. The family is the font's internal name, which libass matches.
Widths are average glyph advances as a share of the em, measured once with fontTools: `mixed` over mixed-case
English text with digits and spaces, `upper` over the same in capitals. They size text to fit without loading
the font at render time.
"""

import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

FontId = Literal[
    "archivo-black",
    "anton",
    "bebas-neue",
    "bangers",
    "titan-one",
    "russo-one",
    "alfa-slab-one",
    "rubik-mono-one",
]
FONTS_DIRECTORY = Path(__file__).parent / "fonts"
# The folder libass reads fonts from, beside captions.ass in a render's working directory.
RENDER_FONTS_FOLDER = "fonts"
DEFAULT_FONT: FontId = "archivo-black"


@dataclass(frozen=True)
class ClipFont:
    id: FontId
    family: str
    folder: str
    file: str
    mixed_width: float
    upper_width: float

    @property
    def path(self) -> Path:
        return FONTS_DIRECTORY / self.folder / self.file


CLIP_FONTS: dict[str, ClipFont] = {
    font.id: font
    for font in (
        ClipFont(
            "archivo-black",
            "Archivo Black",
            "archivoblack",
            "ArchivoBlack-Regular.ttf",
            0.607,
            0.675,
        ),
        ClipFont("anton", "Anton", "anton", "Anton-Regular.ttf", 0.421, 0.428),
        ClipFont("bebas-neue", "Bebas Neue", "bebasneue", "BebasNeue-Regular.ttf", 0.349, 0.350),
        ClipFont("bangers", "Bangers", "bangers", "Bangers-Regular.ttf", 0.383, 0.384),
        ClipFont("titan-one", "Titan One", "titanone", "TitanOne-Regular.ttf", 0.570, 0.591),
        ClipFont("russo-one", "Russo One", "russoone", "RussoOne-Regular.ttf", 0.555, 0.602),
        ClipFont(
            "alfa-slab-one", "Alfa Slab One", "alfaslabone", "AlfaSlabOne-Regular.ttf", 0.600, 0.672
        ),
        ClipFont(
            "rubik-mono-one",
            "Rubik Mono One",
            "rubikmonoone",
            "RubikMonoOne-Regular.ttf",
            0.850,
            0.850,
        ),
    )
}


def install_fonts(directory: Path, font_ids: set[str]) -> None:
    """Copy the fonts a render uses next to its captions, so libass never falls back to a system font."""
    target = directory / RENDER_FONTS_FOLDER
    target.mkdir(parents=True, exist_ok=True)
    for font_id in font_ids:
        font = CLIP_FONTS[font_id]
        shutil.copyfile(font.path, target / font.file)

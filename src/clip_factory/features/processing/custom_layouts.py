import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .fonts import DEFAULT_FONT, FONT_ID_PATTERN
from .framing import FramingPlan, NormalizedRectangle
from .inspection import inspect_media
from .layouts import CAPTIONS_FILTER, PIXEL_ALIGNMENT, TARGET_HEIGHT, TARGET_WIDTH, _webcam_crop

CUSTOM_LAYOUT: Literal["custom"] = "custom"
CUSTOM_LAYOUT_PREFIX = "custom:"
CUSTOM_LAYOUT_VERSION: Literal[1] = 1
MAXIMUM_PANELS = 4
MINIMUM_PANEL_SIDE = 64
MAXIMUM_BORDER = 24
MINIMUM_BAND_HEIGHT = 40
MAXIMUM_BAND_HEIGHT = 400
MINIMUM_CAPTION_Y = 200
MAXIMUM_CAPTION_Y = 1800
# Captions are centred on this x; the bounds keep a three-word group on the canvas.
MINIMUM_CAPTION_X = 200
MAXIMUM_CAPTION_X = TARGET_WIDTH - 200
# The smallest source region a panel may crop, as a share of each source side.
MINIMUM_REGION_SIDE = 0.03
HEX_COLOUR = r"^#[0-9a-fA-F]{6}$"
# Webcam panels in a preview without a known webcam box are filled with this neutral grey.
WEBCAM_PLACEHOLDER = "#3a3a40"
# Below this relative luminance a band is dark, so its title is set in white.
DARK_BAND_LUMINANCE = 0.5
# Text sizes in canvas pixels. Titles that do not fit their band shrink below the chosen size on their own.
MINIMUM_TITLE_SIZE = 28
MAXIMUM_TITLE_SIZE = 120
DEFAULT_TITLE_SIZE = 58
MINIMUM_CAPTION_SIZE = 40
MAXIMUM_CAPTION_SIZE = 140
DEFAULT_CAPTION_SIZE = 84
# Text styling bounds, in canvas pixels or percent.
MAXIMUM_STROKE_WIDTH = 16
MAXIMUM_SHADOW_OFFSET = 12
MINIMUM_LETTER_SPACING = -10
MAXIMUM_LETTER_SPACING = 40
DEFAULT_SHADOW_OPACITY = 61

Colour = str
TextCase = Literal["as_written", "upper", "lower"]
TextAlign = Literal["left", "center", "right"]


def _strict() -> ConfigDict:
    return ConfigDict(extra="forbid", strict=True, frozen=True)


class CanvasRect(BaseModel):
    """A rectangle on the 1080 x 1920 canvas, in whole even pixels so every filter keeps even dimensions."""

    model_config = _strict()
    x: int = Field(ge=0, lt=TARGET_WIDTH)
    y: int = Field(ge=0, lt=TARGET_HEIGHT)
    width: int = Field(ge=MINIMUM_PANEL_SIDE, le=TARGET_WIDTH)
    height: int = Field(ge=MINIMUM_PANEL_SIDE, le=TARGET_HEIGHT)

    @model_validator(mode="after")
    def on_canvas(self) -> "CanvasRect":
        if any(value % PIXEL_ALIGNMENT for value in (self.x, self.y, self.width, self.height)):
            raise ValueError("Panel positions and sizes must be even pixels")
        if self.x + self.width > TARGET_WIDTH or self.y + self.height > TARGET_HEIGHT:
            raise ValueError("Panel must stay on the canvas")
        return self


class PanelBorder(BaseModel):
    model_config = _strict()
    width: int = Field(ge=0, le=MAXIMUM_BORDER, multiple_of=PIXEL_ALIGNMENT)
    color: Colour = Field(pattern=HEX_COLOUR)


class LayoutPanel(BaseModel):
    model_config = _strict()
    source: Literal["gameplay", "webcam", "region"]
    # The part of the source a region panel shows; required for regions and only for them.
    region: NormalizedRectangle | None = None
    frame: CanvasRect
    fit: Literal["cover", "contain"] = "cover"
    border: PanelBorder | None = None

    @model_validator(mode="after")
    def region_matches_source(self) -> "LayoutPanel":
        if (self.source == "region") != (self.region is not None):
            raise ValueError("A region panel needs a region, and only region panels have one")
        if (
            self.region is not None
            and min(self.region.width, self.region.height) < MINIMUM_REGION_SIDE
        ):
            raise ValueError("Region is too small to show")
        return self


class LayoutBackground(BaseModel):
    model_config = _strict()
    kind: Literal["blur", "fill", "color"]
    color: Colour | None = Field(default=None, pattern=HEX_COLOUR)

    @model_validator(mode="after")
    def colour_when_solid(self) -> "LayoutBackground":
        if (self.kind == "color") != (self.color is not None):
            raise ValueError(
                "A solid background needs a colour, and only a solid background has one"
            )
        return self


class TitleBand(BaseModel):
    model_config = _strict()
    y: int = Field(ge=0, lt=TARGET_HEIGHT, multiple_of=PIXEL_ALIGNMENT)
    height: int = Field(ge=MINIMUM_BAND_HEIGHT, le=MAXIMUM_BAND_HEIGHT, multiple_of=PIXEL_ALIGNMENT)
    color: Colour = Field(pattern=HEX_COLOUR)

    @model_validator(mode="after")
    def on_canvas(self) -> "TitleBand":
        if self.y + self.height > TARGET_HEIGHT:
            raise ValueError("Title band must stay on the canvas")
        return self

    @property
    def centre_y(self) -> int:
        return self.y + self.height // 2

    @property
    def dark(self) -> bool:
        red, green, blue = (int(self.color[index : index + 2], 16) / 255 for index in (1, 3, 5))
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue < DARK_BAND_LUMINANCE


class CaptionPlacement(BaseModel):
    model_config = _strict()
    centre_y: int = Field(ge=MINIMUM_CAPTION_Y, le=MAXIMUM_CAPTION_Y)
    centre_x: int = Field(default=TARGET_WIDTH // 2, ge=MINIMUM_CAPTION_X, le=MAXIMUM_CAPTION_X)


class TextStyle(BaseModel):
    """What title and captions share, after CSS and Figma text properties. Defaults are today's look, so layouts
    saved before styling existed render unchanged."""

    model_config = _strict()
    font: str = Field(default=DEFAULT_FONT, pattern=FONT_ID_PATTERN)
    bold: bool = True
    italic: bool = False
    opacity: int = Field(default=100, ge=0, le=100)
    letter_spacing: int = Field(default=0, ge=MINIMUM_LETTER_SPACING, le=MAXIMUM_LETTER_SPACING)
    stroke_color: Colour = Field(default="#000000", pattern=HEX_COLOUR)
    shadow_color: Colour = Field(default="#000000", pattern=HEX_COLOUR)
    shadow_opacity: int = Field(default=DEFAULT_SHADOW_OPACITY, ge=0, le=100)


class TitleText(TextStyle):
    size: int = Field(default=DEFAULT_TITLE_SIZE, ge=MINIMUM_TITLE_SIZE, le=MAXIMUM_TITLE_SIZE)
    # None keeps the automatic look: white with an outline above the picture, black or white by a band's shade.
    color: Colour | None = Field(default=None, pattern=HEX_COLOUR)
    stroke_width: int | None = Field(default=None, ge=0, le=MAXIMUM_STROKE_WIDTH)
    shadow_offset: int | None = Field(default=None, ge=0, le=MAXIMUM_SHADOW_OFFSET)
    case: TextCase = "as_written"
    align: TextAlign = "center"


class CaptionText(TextStyle):
    size: int = Field(
        default=DEFAULT_CAPTION_SIZE, ge=MINIMUM_CAPTION_SIZE, le=MAXIMUM_CAPTION_SIZE
    )
    color: Colour = Field(default="#FFFFFF", pattern=HEX_COLOUR)
    # The word being said.
    highlight: Colour = Field(default="#FFE500", pattern=HEX_COLOUR)
    stroke_width: int = Field(default=7, ge=0, le=MAXIMUM_STROKE_WIDTH)
    shadow_offset: int = Field(default=3, ge=0, le=MAXIMUM_SHADOW_OFFSET)
    case: TextCase = "upper"


class Typography(BaseModel):
    """The fonts and sizes of a layout's title and spoken captions. Layouts saved before fonts existed get
    these defaults, which match the built-in layouts."""

    model_config = _strict()
    title: TitleText = TitleText()
    captions: CaptionText = CaptionText()

    @property
    def font_ids(self) -> set[str]:
        return {self.title.font, self.captions.font}


class CustomLayoutSpec(BaseModel):
    """An owner-designed vertical layout: a background, up to four panels drawn in order (later on top), an
    optional title band and where spoken captions sit."""

    model_config = _strict()
    version: Literal[1] = CUSTOM_LAYOUT_VERSION
    background: LayoutBackground
    panels: list[LayoutPanel] = Field(min_length=1, max_length=MAXIMUM_PANELS)
    band: TitleBand | None = None
    captions: CaptionPlacement
    typography: Typography = Typography()

    @property
    def uses_webcam(self) -> bool:
        return any(panel.source == "webcam" for panel in self.panels)


def custom_layout_id(preference: str) -> str | None:
    """The layout ID of a `custom:<id>` preference, or None for a built-in preference."""
    if not preference.startswith(CUSTOM_LAYOUT_PREFIX):
        return None
    identifier = preference.removeprefix(CUSTOM_LAYOUT_PREFIX)
    return identifier or None


def _colour(value: str) -> str:
    return f"0x{value.removeprefix('#')}"


def _region_crop(region: NormalizedRectangle, width: int, height: int) -> str:
    left = math.floor(region.x * width / PIXEL_ALIGNMENT) * PIXEL_ALIGNMENT
    top = math.floor(region.y * height / PIXEL_ALIGNMENT) * PIXEL_ALIGNMENT
    right = math.floor((region.x + region.width) * width / PIXEL_ALIGNMENT) * PIXEL_ALIGNMENT
    bottom = math.floor((region.y + region.height) * height / PIXEL_ALIGNMENT) * PIXEL_ALIGNMENT
    if right - left < PIXEL_ALIGNMENT or bottom - top < PIXEL_ALIGNMENT:
        raise ValueError("Region is too small for this source")
    return f"crop={right - left}:{bottom - top}:{left}:{top},"


def custom_render_filter(spec: CustomLayoutSpec, source: Path, framing: FramingPlan | None) -> str:
    """Compiles a layout into one ffmpeg filter graph ending in `[v]`, captions included. Webcam panels take
    the recording's verified webcam box, so a layout that needs one fails without supported framing evidence."""
    spec = CustomLayoutSpec.model_validate(spec.model_dump())
    webcam = f"{_webcam_crop(source, framing)}," if spec.uses_webcam else None
    regions = any(panel.source == "region" for panel in spec.panels)
    media = inspect_media(source) if regions else None
    size = (media.width, media.height) if media is not None else None
    return _compile(spec, size, webcam, captions=True)


def custom_preview_filter(
    spec: CustomLayoutSpec, width: int, height: int, webcam: NormalizedRectangle | None
) -> str:
    """The same graph for a still preview of a `width` x `height` source, drawing the sample title and
    captions written beside it. Webcam panels use the given box; without one they show a neutral placeholder,
    since the preview may come from a recording whose webcam has not been found."""
    spec = CustomLayoutSpec.model_validate(spec.model_dump())
    crop = _region_crop(webcam, width, height) if webcam is not None else None
    return _compile(spec, (width, height), crop, captions=True)


def _compile(
    spec: CustomLayoutSpec, size: tuple[int, int] | None, webcam: str | None, *, captions: bool
) -> str:
    count = len(spec.panels)
    parts = [f"[0:v]split={count + 1}[bg]{''.join(f'[p{index}]' for index in range(count))}"]

    # Background: gameplay cropped to the canvas, then blurred and darkened, or painted over in one colour.
    canvas = f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=increase,crop={TARGET_WIDTH}:{TARGET_HEIGHT},setsar=1"
    if spec.background.kind == "blur":
        canvas += ",boxblur=24:2,eq=brightness=-0.08"
    elif spec.background.kind == "color":
        assert spec.background.color is not None
        canvas += f",drawbox=x=0:y=0:w=iw:h=ih:color={_colour(spec.background.color)}:t=fill"
    parts.append(f"[bg]{canvas}[c0]")

    # Panels: crop the source, fit the frame, add the border, then lay it over the canvas in order.
    for index, panel in enumerate(spec.panels):
        frame = panel.frame
        placeholder = ""
        if panel.source == "webcam":
            crop = webcam or ""
            if webcam is None:
                placeholder = (
                    f",drawbox=x=0:y=0:w=iw:h=ih:color={_colour(WEBCAM_PLACEHOLDER)}:t=fill"
                )
        elif panel.source == "region":
            assert panel.region is not None and size is not None
            crop = _region_crop(panel.region, *size)
        else:
            crop = ""
        if panel.fit == "cover":
            fit = f"scale={frame.width}:{frame.height}:force_original_aspect_ratio=increase,crop={frame.width}:{frame.height}"
            x, y = str(frame.x), str(frame.y)
        else:
            fit = f"scale={frame.width}:{frame.height}:force_original_aspect_ratio=decrease"
            x, y = f"{frame.x}+({frame.width}-w)/2", f"{frame.y}+({frame.height}-h)/2"
        border = ""
        if panel.border is not None and panel.border.width:
            edge = panel.border.width
            border = f",pad=iw+{2 * edge}:ih+{2 * edge}:{edge}:{edge}:color={_colour(panel.border.color)}"
            # A contained panel is centred by its padded size, which already keeps the border outside the
            # picture; a covering panel moves back by the border so the picture stays on its frame.
            if panel.fit == "cover":
                x, y = f"{x}-{edge}", f"{y}-{edge}"
        parts.append(f"[p{index}]{crop}{fit},setsar=1{placeholder}{border}[q{index}]")
        parts.append(f"[c{index}][q{index}]overlay=x={x}:y={y}[c{index + 1}]")

    finish = []
    if spec.band is not None:
        band = spec.band
        finish.append(
            f"drawbox=x=0:y={band.y}:w={TARGET_WIDTH}:h={band.height}:color={_colour(band.color)}:t=fill"
        )
    if captions:
        finish.append(CAPTIONS_FILTER)
    parts.append(f"[c{count}]{','.join(finish) or 'null'}[v]")
    return ";".join(parts)

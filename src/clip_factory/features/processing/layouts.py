import hashlib
import math
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import StringConstraints

from .framing import FramingPlan
from .inspection import inspect_media

# Captions are drawn by libass from the fonts installed beside them, never from system fonts.
CAPTIONS_FILTER = "ass=captions.ass:fontsdir=fonts"
TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
WEBCAM_PANEL_HEIGHT = 640
PIXEL_ALIGNMENT = 2

# Stacked layout: a facecam panel, a white title band at the seam, then gameplay filling the rest of the frame.
STACK_CAMERA_HEIGHT = 700
STACK_BAND_HEIGHT = 180
STACK_GAMEPLAY_HEIGHT = TARGET_HEIGHT - STACK_CAMERA_HEIGHT - STACK_BAND_HEIGHT

# Where each layout's spoken captions sit (ASS centre y). They avoid the facecam, the title band, the
# blurred layout's centred gameplay and the bottom 18% that YouTube's Shorts player covers with its own text.
CAPTION_CENTRE_Y = {"fill": 1380, "blur": 1480, "react": 1480, "stack": 1480}
ClipLayout = Literal["blur", "fill", "react", "stack"]
# An owner-designed layout is chosen as `custom:<layout id>`; the ID is a UUID from the layouts store.
CustomLayoutPreference = Annotated[
    str,
    StringConstraints(
        pattern=r"^custom:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    ),
]
ClipLayoutPreference = ClipLayout | Literal["auto"] | CustomLayoutPreference
DEFAULT_CLIP_LAYOUT: ClipLayoutPreference = "auto"
UNFRAMED_LAYOUT_FALLBACK: ClipLayout = "fill"
FRAMED_LAYOUTS = frozenset({"react", "stack"})
LAYOUTS = frozenset(get_args(ClipLayout))


def _webcam_crop(source: Path, framing: FramingPlan | None) -> str:
    """The source crop of the proposed webcam, after proving the framing plan belongs to this exact source."""
    if framing is None:
        raise ValueError("Facecam layouts require supported webcam evidence")
    plan = FramingPlan.model_validate(framing.model_dump())
    if not plan.supported or plan.webcam_rect is None:
        raise ValueError("Facecam layouts require supported webcam evidence")
    media = inspect_media(source)
    with source.open("rb") as incoming:
        digest = hashlib.file_digest(incoming, "sha256").hexdigest()
    if digest != plan.source_digest or (media.width, media.height) != (
        plan.source_width,
        plan.source_height,
    ):
        raise ValueError("Framing evidence does not match source media")
    rectangle = plan.webcam_rect
    left = math.floor(rectangle.x * media.width / PIXEL_ALIGNMENT) * PIXEL_ALIGNMENT
    top = math.floor(rectangle.y * media.height / PIXEL_ALIGNMENT) * PIXEL_ALIGNMENT
    right = (
        math.floor((rectangle.x + rectangle.width) * media.width / PIXEL_ALIGNMENT)
        * PIXEL_ALIGNMENT
    )
    bottom = (
        math.floor((rectangle.y + rectangle.height) * media.height / PIXEL_ALIGNMENT)
        * PIXEL_ALIGNMENT
    )
    width, height = right - left, bottom - top
    if width < PIXEL_ALIGNMENT or height < PIXEL_ALIGNMENT:
        raise ValueError("Webcam region is too small for the render profile")
    return f"crop={width}:{height}:{left}:{top}"


def render_filter(layout: str, source: Path, framing: FramingPlan | None) -> str:
    if layout == "fill":
        return f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,{CAPTIONS_FILTER}[v]"
    if layout == "blur":
        # A darkened backdrop, with the gameplay raised so the captions below it sit on the backdrop.
        return (
            "[0:v]split=2[bg][fg];[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=24:2,eq=brightness=-0.08[b];"
            "[fg]scale=1080:1920:force_original_aspect_ratio=decrease[f];"
            f"[b][f]overlay=(W-w)/2:(H-h)/2-80,{CAPTIONS_FILTER}[v]"
        )
    if layout not in FRAMED_LAYOUTS:
        raise ValueError("Unsupported render layout")
    camera = _webcam_crop(source, framing)
    if layout == "stack":
        top_height = STACK_CAMERA_HEIGHT + STACK_BAND_HEIGHT
        return (
            f"[0:v]split=2[cam][game];[cam]{camera},"
            f"scale={TARGET_WIDTH}:{STACK_CAMERA_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_WIDTH}:{STACK_CAMERA_HEIGHT},setsar=1,"
            f"pad={TARGET_WIDTH}:{top_height}:0:0:color=white[top];"
            f"[game]scale={TARGET_WIDTH}:{STACK_GAMEPLAY_HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={TARGET_WIDTH}:{STACK_GAMEPLAY_HEIGHT},setsar=1[gameplay];"
            f"[top][gameplay]vstack=inputs=2,{CAPTIONS_FILTER}[v]"
        )
    gameplay_height = TARGET_HEIGHT - WEBCAM_PANEL_HEIGHT
    return (
        f"[0:v]split=3[cam][bg][game];[cam]{camera},"
        f"scale={TARGET_WIDTH}:{WEBCAM_PANEL_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{WEBCAM_PANEL_HEIGHT}[camera];"
        f"[bg]scale={TARGET_WIDTH}:{gameplay_height}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{gameplay_height},boxblur=30:1[b];"
        f"[game]scale={TARGET_WIDTH}:{gameplay_height}:force_original_aspect_ratio=decrease[g];"
        "[b][g]overlay=(W-w)/2:(H-h)/2[gameplay];"
        f"[camera][gameplay]vstack=inputs=2,{CAPTIONS_FILTER}[v]"
    )

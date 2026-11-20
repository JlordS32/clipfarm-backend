import hashlib
import math
from pathlib import Path

from .framing import FramingPlan
from .inspection import inspect_media

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
WEBCAM_PANEL_HEIGHT = 640
PIXEL_ALIGNMENT = 2


def render_filter(layout: str, source: Path, framing: FramingPlan | None) -> str:
    if layout == "fill":
        return "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,ass=captions.ass[v]"
    if layout == "blur":
        return (
            "[0:v]split=2[bg][fg];[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,boxblur=30:1[b];[fg]scale=1080:1920:force_original_aspect_ratio=decrease[f];"
            "[b][f]overlay=(W-w)/2:(H-h)/2,ass=captions.ass[v]"
        )
    if layout != "react" or framing is None:
        raise ValueError("Unsupported render layout or missing framing evidence")
    plan = FramingPlan.model_validate(framing.model_dump())
    if not plan.supported or plan.webcam_rect is None:
        raise ValueError("Reaction layout requires supported webcam evidence")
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
    gameplay_height = TARGET_HEIGHT - WEBCAM_PANEL_HEIGHT
    return (
        f"[0:v]split=3[cam][bg][game];[cam]crop={width}:{height}:{left}:{top},"
        f"scale={TARGET_WIDTH}:{WEBCAM_PANEL_HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{WEBCAM_PANEL_HEIGHT}[camera];"
        f"[bg]scale={TARGET_WIDTH}:{gameplay_height}:force_original_aspect_ratio=increase,"
        f"crop={TARGET_WIDTH}:{gameplay_height},boxblur=30:1[b];"
        f"[game]scale={TARGET_WIDTH}:{gameplay_height}:force_original_aspect_ratio=decrease[g];"
        "[b][g]overlay=(W-w)/2:(H-h)/2[gameplay];"
        "[camera][gameplay]vstack=inputs=2,ass=captions.ass[v]"
    )

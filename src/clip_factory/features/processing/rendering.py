import subprocess
from pathlib import Path
from typing import Protocol

from clip_factory.infrastructure.cpu import media_threads

from .captions import build_captions
from .custom_layouts import CUSTOM_LAYOUT, CustomLayoutSpec, Typography, custom_render_filter
from .evidence import Transcript
from .fonts import BUNDLED_FONTS, FontLibrary
from .framing import FramingPlan
from .inspection import MediaInfo, inspect_media
from .layouts import LAYOUTS, TARGET_HEIGHT, TARGET_WIDTH, render_filter

FFMPEG_RENDERER_ID = "ffmpeg-v1"


class ClipRenderer(Protocol):
    def render(
        self,
        source: Path,
        transcript: Transcript,
        start_ms: int,
        end_ms: int,
        title: str,
        layout: str,
        directory: Path,
        *,
        framing: FramingPlan | None = None,
        layout_spec: CustomLayoutSpec | None = None,
        fonts: FontLibrary = BUNDLED_FONTS,
    ) -> Path: ...


class FFmpegRenderer:
    def render(
        self,
        source: Path,
        transcript: Transcript,
        start_ms: int,
        end_ms: int,
        title: str,
        layout: str,
        directory: Path,
        *,
        framing: FramingPlan | None = None,
        layout_spec: CustomLayoutSpec | None = None,
        fonts: FontLibrary = BUNDLED_FONTS,
    ) -> Path:
        custom = layout == CUSTOM_LAYOUT
        if (layout not in LAYOUTS and not custom) or custom != (layout_spec is not None):
            raise ValueError("Unsupported render specification")
        if not 0 <= start_ms < end_ms:
            raise ValueError("Unsupported render specification")
        directory.mkdir(parents=True, exist_ok=True)
        duration = end_ms - start_ms
        (directory / "captions.ass").write_text(
            build_captions(transcript.words, start_ms, end_ms, title, layout, layout_spec, fonts),
            encoding="utf-8",
        )
        typography = layout_spec.typography if layout_spec is not None else Typography()
        fonts.install(directory, typography.font_ids)
        output = directory / "clip.mp4"
        filters = (
            custom_render_filter(layout_spec, source, framing)
            if layout_spec is not None
            else render_filter(layout, source, framing)
        )
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                str(start_ms / 1000),
                "-i",
                str(source.resolve()),
                "-t",
                str(duration / 1000),
                "-filter_complex",
                filters,
                "-map",
                "[v]",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-threads",
                str(media_threads()),
                "-crf",
                "23",
                "-r",
                "30",
                "-c:a",
                "aac",
                "-af",
                "loudnorm=I=-16:TP=-1.5:LRA=11",
                "-movflags",
                "+faststart",
                str(output.resolve()),
            ],
            cwd=directory,
            capture_output=True,
            check=True,
            timeout=300,
        )
        validate_render(output, duration)
        return output


def validate_render(path: Path, expected_duration_ms: int) -> MediaInfo:
    media = inspect_media(path)
    tolerance_ms = 150
    if (media.width, media.height) != (TARGET_WIDTH, TARGET_HEIGHT) or not media.has_audio:
        raise ValueError("Output dimensions or audio failed validation")
    if abs(media.duration_ms - expected_duration_ms) > tolerance_ms:
        raise ValueError("Output duration failed validation")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(path.resolve()), "-f", "null", "-"],
        capture_output=True,
        check=True,
        timeout=120,
    )
    return media

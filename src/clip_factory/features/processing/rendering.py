import subprocess
from pathlib import Path
from typing import Protocol

from .evidence import Transcript
from .inspection import MediaInfo, inspect_media

TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
CAPTION_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Word,Arial,56,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,3,0,2,70,70,220,1
Style: Title,Arial,62,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,1,0,0,0,100,100,0,0,1,3,0,8,70,70,150,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def caption_time(milliseconds: int) -> str:
    centiseconds = milliseconds // 10
    return f"{centiseconds // 360000}:{centiseconds // 6000 % 60:02}:{centiseconds // 100 % 60:02}.{centiseconds % 100:02}"


def caption_text(text: str) -> str:
    return (
        text.replace("\\", "／")
        .replace("{", "(")
        .replace("}", ")")
        .replace("\n", " ")
        .replace("\r", " ")
    )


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
    ) -> Path:
        if layout not in {"blur", "fill"} or not 0 <= start_ms < end_ms:
            raise ValueError("Unsupported render specification")
        directory.mkdir(parents=True, exist_ok=True)
        duration = end_ms - start_ms
        lines = [
            CAPTION_HEADER,
            f"Dialogue: 0,0:00:00.00,{caption_time(duration)},Title,,0,0,0,,{caption_text(title)}\n",
        ]
        for word in transcript.words:
            start = max(0, word.start_ms - start_ms)
            end = min(duration, word.end_ms - start_ms)
            if end > start:
                lines.append(
                    f"Dialogue: 0,{caption_time(start)},{caption_time(end)},Word,,0,0,0,,{caption_text(word.text)}\n"
                )
        (directory / "captions.ass").write_text("".join(lines), encoding="utf-8")
        output = directory / "clip.mp4"
        if layout == "fill":
            filters = "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,ass=captions.ass[v]"
        else:
            filters = (
                "[0:v]split=2[bg][fg];[bg]scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,boxblur=30:1[b];[fg]scale=1080:1920:force_original_aspect_ratio=decrease[f];"
                "[b][f]overlay=(W-w)/2:(H-h)/2,ass=captions.ass[v]"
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

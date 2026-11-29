import logging
import subprocess
import tempfile
from pathlib import Path

from clip_factory.features.processing import inspect_media
from clip_factory.infrastructure.cpu import media_threads
from clip_factory.infrastructure.logging import log_event
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .contracts import MEDIA_TIMEOUT_SECONDS, CaptureError, ClosedSegment
from .segments import contiguous_window

logger = logging.getLogger(__name__)
OUTPUT_DURATION_TOLERANCE_MS = 250
# The render encodes again, so the window it reads is kept near-lossless.
INTERMEDIATE_CRF = 18


def materialize_window(
    segments: list[ClosedSegment],
    start_ms: int,
    end_ms: int,
    destination: Path,
    *,
    executable: str = "ffmpeg",
) -> Path:
    if start_ms < 0 or end_ms <= start_ms or end_ms - start_ms > SOURCE_WINDOW_MAX_MS:
        raise ValueError("Materialized source must be a bounded valid window")
    chosen = contiguous_window(segments, start_ms, end_ms)
    if destination.exists():
        raise ValueError("Materialization cannot overwrite an existing output")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clipfarm-window-", dir=destination.parent) as scratch:
        scratch_root = Path(scratch)
        listing = scratch_root / "segments.txt"
        entries = []
        for segment in chosen:
            # The concat syntax is interpreted by FFmpeg, not a shell.
            escaped = str(segment.path.resolve()).replace("\\", "/").replace("'", "'\\''")
            entries.append(f"file '{escaped}'")
        listing.write_text("\n".join(entries) + "\n", encoding="utf-8")
        temporary = scratch_root / "source.mp4"
        args = [
            executable,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-ss",
            f"{(start_ms - chosen[0].start_ms) / 1000:.3f}",
            "-t",
            f"{(end_ms - start_ms) / 1000:.3f}",
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(INTERMEDIATE_CRF),
            "-threads",
            str(media_threads()),
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(temporary),
        ]
        try:
            subprocess.run(args, check=True, capture_output=True, timeout=MEDIA_TIMEOUT_SECONDS)
            media = inspect_media(temporary)
            if abs(media.duration_ms - (end_ms - start_ms)) > OUTPUT_DURATION_TOLERANCE_MS:
                raise CaptureError("Materialized source duration does not match its window")
            temporary.replace(destination)
            return destination
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            log_event(logger, logging.WARNING, "capture.materialize.failed", reason=error)
            raise CaptureError("Native source materialization failed") from None

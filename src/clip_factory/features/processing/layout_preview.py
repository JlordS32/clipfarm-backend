import subprocess
from pathlib import Path

from .custom_layouts import CustomLayoutSpec, custom_preview_filter
from .framing import NormalizedRectangle
from .inspection import inspect_media

PREVIEW_TIMEOUT_SECONDS = 30
# Without a recording, the preview draws on a generated 16:9 test card so every panel still shows something.
TEST_PATTERN_WIDTH, TEST_PATTERN_HEIGHT = 1920, 1080
TEST_PATTERN = f"testsrc2=s={TEST_PATTERN_WIDTH}x{TEST_PATTERN_HEIGHT}:r=1:d=1"


def render_layout_still(
    spec: CustomLayoutSpec,
    destination: Path,
    *,
    source: Path | None = None,
    webcam: NormalizedRectangle | None = None,
    at_ms: int = 0,
) -> Path:
    """One PNG frame of a layout, without captions: from `source` at `at_ms` (clamped into the video), or from a
    test card when there is no source."""
    if source is None:
        inputs = ["-f", "lavfi", "-i", TEST_PATTERN]
        width, height = TEST_PATTERN_WIDTH, TEST_PATTERN_HEIGHT
    else:
        media = inspect_media(source)
        seconds = max(0, min(at_ms, media.duration_ms - 1)) / 1000
        inputs = ["-ss", f"{seconds:.3f}", "-i", str(source.resolve())]
        width, height = media.width, media.height
    graph = custom_preview_filter(spec, width, height, webcam)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            *inputs,
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            "-frames:v",
            "1",
            str(destination.resolve()),
        ],
        check=True,
        capture_output=True,
        timeout=PREVIEW_TIMEOUT_SECONDS,
    )
    return destination


def extract_source_frame(destination: Path, *, source: Path | None = None, at_ms: int = 0) -> Path:
    """The untouched source frame a layout editor draws its panels over: `source` at `at_ms` (clamped into the
    video), or the test card when there is no source."""
    if source is None:
        inputs = ["-f", "lavfi", "-i", TEST_PATTERN]
    else:
        media = inspect_media(source)
        seconds = max(0, min(at_ms, media.duration_ms - 1)) / 1000
        inputs = ["-ss", f"{seconds:.3f}", "-i", str(source.resolve())]
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", *inputs, "-frames:v", "1", str(destination.resolve())],
        check=True,
        capture_output=True,
        timeout=PREVIEW_TIMEOUT_SECONDS,
    )
    return destination

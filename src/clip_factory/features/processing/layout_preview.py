import subprocess
from pathlib import Path

from .captions import build_captions
from .custom_layouts import CUSTOM_LAYOUT, CustomLayoutSpec, custom_preview_filter
from .evidence import Word
from .fonts import install_fonts
from .framing import NormalizedRectangle
from .inspection import inspect_media

PREVIEW_TIMEOUT_SECONDS = 30
# Without a recording, the preview draws on a generated 16:9 test card so every panel still shows something.
TEST_PATTERN_WIDTH, TEST_PATTERN_HEIGHT = 1920, 1080
TEST_PATTERN = f"testsrc2=s={TEST_PATTERN_WIDTH}x{TEST_PATTERN_HEIGHT}:r=1:d=1"
# Sample text so the owner sees the chosen fonts, sizes and positions before any clip is rendered.
SAMPLE_TITLE = "Your clip title appears here"
SAMPLE_WORDS = (
    Word(text="what", start_ms=0, end_ms=600),
    Word(text="a", start_ms=600, end_ms=700),
    Word(text="landing", start_ms=700, end_ms=1200),
)
SAMPLE_DURATION_MS = 2000


def render_layout_still(
    spec: CustomLayoutSpec,
    destination: Path,
    *,
    source: Path | None = None,
    webcam: NormalizedRectangle | None = None,
    at_ms: int = 0,
) -> Path:
    """One PNG frame of a layout with a sample title and caption in its fonts: from `source` at `at_ms`
    (clamped into the video), or from a test card when there is no source. The captions and fonts are written
    next to `destination`, which must be in a scratch folder of its own."""
    if source is None:
        inputs = ["-f", "lavfi", "-i", TEST_PATTERN]
        width, height = TEST_PATTERN_WIDTH, TEST_PATTERN_HEIGHT
    else:
        media = inspect_media(source)
        seconds = max(0, min(at_ms, media.duration_ms - 1)) / 1000
        inputs = ["-ss", f"{seconds:.3f}", "-i", str(source.resolve())]
        width, height = media.width, media.height
    graph = custom_preview_filter(spec, width, height, webcam)
    folder = destination.parent
    (folder / "captions.ass").write_text(
        build_captions(
            list(SAMPLE_WORDS), 0, SAMPLE_DURATION_MS, SAMPLE_TITLE, CUSTOM_LAYOUT, spec
        ),
        encoding="utf-8",
    )
    install_fonts(folder, spec.typography.font_ids)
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
        # libass reads captions.ass and the fonts folder relative to the working directory.
        cwd=folder,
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

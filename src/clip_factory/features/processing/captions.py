from collections.abc import Sequence

from .custom_layouts import MINIMUM_TITLE_SIZE, CustomLayoutSpec, Typography
from .evidence import Word
from .fonts import CLIP_FONTS
from .layouts import (
    CAPTION_CENTRE_Y,
    STACK_BAND_HEIGHT,
    STACK_CAMERA_HEIGHT,
    TARGET_WIDTH,
)

# Spoken captions are big uppercase groups of up to three words with the word being said highlighted, the
# short-form convention viewers read at a glance. ASS colours are &HAABBGGRR, so the highlight is #FFE500.
# Font families come from the bundled font registry only, so no owner text ever reaches a style line.
CAPTION_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Spoken,{spoken_font},{spoken_size},&H00FFFFFF,&H0000E5FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Title,{title_font},{title_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,8,70,70,150,1
Style: Band,{title_font},{band_size},&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,5,60,60,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
# Built-in layouts keep their original sizes: a slightly larger title above the picture than in the band.
BUILT_IN_TITLE_SIZE = 62
HIGHLIGHT = "&H0000E5FF&"
PLAIN = "&H00FFFFFF&"
GROUP_POP = "{\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}"
MAX_GROUP_WORDS = 3
PAUSE_BREAK_MS = 600
SENTENCE_ENDINGS = (".", "?", "!", ",")
TRAILING_HOLD_MS = 400
MAXIMUM_HOLD_MS = 800
# Band and caption text keeps this much canvas free at each side (the styles' 60 px margins).
TEXT_SIDE_MARGIN = 60
BAND_LINES = 3
# Lines sit this far apart as a share of the font size; the band keeps a little air above and below.
LINE_HEIGHT = 1.15
BAND_VERTICAL_FILL = 0.9
# The group's growing pop starts at 112%, so a group must fit at that scale.
GROUP_POP_SCALE = 1.12
ELLIPSIS = "…"


def caption_header(typography: Typography, *, built_in: bool) -> str:
    title = CLIP_FONTS[typography.title.font]
    spoken = CLIP_FONTS[typography.captions.font]
    return CAPTION_HEADER.format(
        spoken_font=spoken.family,
        spoken_size=typography.captions.size,
        title_font=title.family,
        title_size=BUILT_IN_TITLE_SIZE if built_in else typography.title.size,
        band_size=typography.title.size,
    )


def fit_band_title(text: str, typography: Typography, band_height: int) -> tuple[list[str], int]:
    """Lines and font size that keep a title inside its band: wrapped by measured glyph width, shrunk until
    the lines fit the band's height, then cut short with an ellipsis if even the smallest size cannot."""
    font = CLIP_FONTS[typography.title.font]
    usable_width = TARGET_WIDTH - 2 * TEXT_SIDE_MARGIN
    size = typography.title.size
    while True:
        per_line = max(1, int(usable_width / (size * font.mixed_width)))
        lines = _wrap(text, per_line)
        fits = (
            len(lines) <= BAND_LINES
            and len(lines) * size * LINE_HEIGHT <= band_height * BAND_VERTICAL_FILL
        )
        if fits or size <= MINIMUM_TITLE_SIZE:
            break
        size -= 2
    rows = max(1, min(BAND_LINES, int(band_height * BAND_VERTICAL_FILL / (size * LINE_HEIGHT))))
    if len(lines) > rows:
        lines = lines[:rows]
        lines[-1] = lines[-1][: max(1, per_line - 1)].rstrip() + ELLIPSIS
    return lines, size


def _group_size(text: str, typography: Typography) -> int | None:
    """A smaller size when a caption group would run off the canvas at the chosen one, else None."""
    font = CLIP_FONTS[typography.captions.font]
    usable_width = TARGET_WIDTH - 2 * TEXT_SIDE_MARGIN
    width = len(text) * typography.captions.size * font.upper_width * GROUP_POP_SCALE
    if width <= usable_width:
        return None
    return max(1, int(usable_width / (len(text) * font.upper_width * GROUP_POP_SCALE)))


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


def _groups(words: Sequence[Word]) -> list[list[Word]]:
    """Split words into display groups: at most three, breaking at pauses and sentence ends. An owner-edited cue
    that already holds a phrase is shown on its own."""
    groups: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        phrase = " " in word.text.strip()
        if current and (
            phrase
            or len(current) == MAX_GROUP_WORDS
            or word.start_ms - current[-1].end_ms > PAUSE_BREAK_MS
            or current[-1].text.rstrip().endswith(SENTENCE_ENDINGS)
            or " " in current[-1].text.strip()
        ):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    return groups


def _wrap(text: str, width: int) -> list[str]:
    lines: list[str] = []
    for word in text.split():
        if lines and len(lines[-1]) + 1 + len(word) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines


def _title_event(
    title: str, layout: str, duration: int, spec: CustomLayoutSpec | None, typography: Typography
) -> str:
    text = caption_text(title).strip()
    if not text:
        return ""
    band = spec.band if spec is not None else None
    if layout != "stack" and band is None:
        return f"Dialogue: 2,0:00:00.00,{caption_time(duration)},Title,,0,0,0,,{text}\n"
    band_height = band.height if band is not None else STACK_BAND_HEIGHT
    lines, fitted = fit_band_title(text, typography, band_height)
    size = f"\\fs{fitted}" if fitted != typography.title.size else ""
    band_centre = (
        band.centre_y if band is not None else STACK_CAMERA_HEIGHT + STACK_BAND_HEIGHT // 2
    )
    # The band style is black text for the white stack band; a dark custom band gets white text instead.
    colour = f"\\c{PLAIN}" if band is not None and band.dark else ""
    centre = f"({TARGET_WIDTH // 2},{band_centre})"
    return (
        f"Dialogue: 2,0:00:00.00,{caption_time(duration)},Band,,0,0,0,,"
        f"{{\\pos{centre}{size}{colour}}}{'\\N'.join(lines)}\n"
    )


def build_captions(
    words: Sequence[Word],
    start_ms: int,
    end_ms: int,
    title: str,
    layout: str,
    spec: CustomLayoutSpec | None = None,
) -> str:
    duration = end_ms - start_ms
    centre_y = spec.captions.centre_y if spec is not None else CAPTION_CENTRE_Y[layout]
    centre_x = spec.captions.centre_x if spec is not None else TARGET_WIDTH // 2
    spoken = [word for word in words if start_ms <= word.start_ms < end_ms and word.text.strip()]
    typography = spec.typography if spec is not None else Typography()
    events = [
        caption_header(typography, built_in=spec is None),
        _title_event(title, layout, duration, spec, typography),
    ]
    groups = _groups(spoken)
    for index, group in enumerate(groups):
        last = group[-1]
        group_end = (
            min(groups[index + 1][0].start_ms, last.end_ms + MAXIMUM_HOLD_MS)
            if index + 1 < len(groups)
            else last.end_ms + TRAILING_HOLD_MS
        )
        for position, word in enumerate(group):
            begin = max(0, word.start_ms - start_ms)
            finish = min(
                duration,
                (group[position + 1].start_ms if position + 1 < len(group) else group_end)
                - start_ms,
            )
            if finish <= begin:
                continue
            text = " ".join(
                f"{{\\c{HIGHLIGHT}}}{caption_text(item.text.upper())}{{\\c{PLAIN}}}"
                if at == position
                else caption_text(item.text.upper())
                for at, item in enumerate(group)
            )
            pop = GROUP_POP if position == 0 else ""
            # A long group shrinks to stay on one line rather than wrapping or leaving the canvas.
            shrunk = _group_size(" ".join(item.text.upper() for item in group), typography)
            size = f"\\fs{shrunk}" if shrunk is not None else ""
            events.append(
                f"Dialogue: 1,{caption_time(begin)},{caption_time(finish)},Spoken,,0,0,0,,"
                f"{{\\pos({centre_x},{centre_y}){size}}}{pop}{text}\n"
            )
    return "".join(events)

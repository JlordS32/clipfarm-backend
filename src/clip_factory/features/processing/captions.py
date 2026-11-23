from collections.abc import Sequence

from .custom_layouts import CustomLayoutSpec
from .evidence import Word
from .layouts import (
    CAPTION_CENTRE_Y,
    STACK_BAND_HEIGHT,
    STACK_CAMERA_HEIGHT,
    TARGET_WIDTH,
)

# Spoken captions are big uppercase groups of up to three words with the word being said highlighted, the
# short-form convention viewers read at a glance. ASS colours are &HAABBGGRR, so the highlight is #FFE500.
CAPTION_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Spoken,Arial Black,84,&H00FFFFFF,&H0000E5FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Title,Arial Black,62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,6,2,8,70,70,150,1
Style: Band,Arial Black,58,&H00000000,&H00000000,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,1,0,0,5,60,60,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
HIGHLIGHT = "&H0000E5FF&"
PLAIN = "&H00FFFFFF&"
GROUP_POP = "{\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}"
MAX_GROUP_WORDS = 3
PAUSE_BREAK_MS = 600
SENTENCE_ENDINGS = (".", "?", "!", ",")
TRAILING_HOLD_MS = 400
MAXIMUM_HOLD_MS = 800
BAND_LINE_CHARACTERS = 26
BAND_LINES = 2
BAND_SMALL_FONT = 46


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


def _title_event(title: str, layout: str, duration: int, spec: CustomLayoutSpec | None) -> str:
    text = caption_text(title).strip()
    if not text:
        return ""
    band = spec.band if spec is not None else None
    if layout != "stack" and band is None:
        return f"Dialogue: 2,0:00:00.00,{caption_time(duration)},Title,,0,0,0,,{text}\n"
    lines = _wrap(text, BAND_LINE_CHARACTERS)
    size = f"\\fs{BAND_SMALL_FONT}" if len(lines) > BAND_LINES else ""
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
    events = [CAPTION_HEADER, _title_event(title, layout, duration, spec)]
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
            events.append(
                f"Dialogue: 1,{caption_time(begin)},{caption_time(finish)},Spoken,,0,0,0,,"
                f"{{\\pos({centre_x},{centre_y})}}{pop}{text}\n"
            )
    return "".join(events)

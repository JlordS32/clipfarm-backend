import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .signals import SIGNAL_STEP_MS, SignalSeries

HEATMAP_PRODUCER = "youtube-heatmap-v1"
CHAT_PRODUCER = "chat-distinct-chatters-v1"
MAXIMUM_CHAT_MESSAGES = 200_000
MAXIMUM_MESSAGE_LENGTH = 500

# Reactions that mark a moment worth clipping. Matched on whole messages, so a laughing emote or "clip it" counts.
CHAT_HYPE = re.compile(
    r"(?i)\b(lmao+|lmfao|lol+|kekw|omegalul|lul|icant|clip (it|that)|no way|holy|w+)\b|[💀😂🤣🔥]"
)
# Messages that are not reactions to the stream: giveaways, raids, links, ads and promotion.
CHAT_NOISE = re.compile(
    r"(?i)giveaway|\braid(ing|ed)?\b|\bbrb\b|be right back|ad break|sponsor|subscribe|discord\.gg|"
    r"https?://|promo code|follow me"
)
CHAT_WORD = re.compile(r"[\w']{2,}|[💀😂🤣🔥]")
CHAT_STOP_WORDS = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "to",
        "of",
        "is",
        "it",
        "in",
        "i",
        "you",
        "that",
        "this",
        "on",
        "for",
        "with",
        "was",
        "are",
        "be",
        "so",
        "but",
        "not",
        "my",
        "me",
        "we",
        "he",
        "she",
        "they",
        "what",
        "just",
        "like",
        "at",
        "as",
        "if",
        "do",
        "get",
        "his",
        "her",
        "its",
        "im",
    ]
)


@dataclass(frozen=True)
class ChatMessage:
    offset_ms: int
    author: str
    text: str


def heatmap_series(heatmap: object, duration_ms: int) -> SignalSeries | None:
    """YouTube's "Most replayed" graph as a per-second series. Returns None when the video has no usable graph."""
    if not isinstance(heatmap, list) or not heatmap:
        return None
    steps = math.ceil(duration_ms / SIGNAL_STEP_MS)
    values: list[float | None] = [None] * steps
    for marker in heatmap:
        if not isinstance(marker, dict):
            return None
        bounds = [marker.get(key) for key in ("start_time", "end_time", "value")]
        numbers = [float(item) for item in bounds if isinstance(item, int | float)]
        if len(numbers) != len(bounds) or not all(math.isfinite(item) for item in numbers):
            return None
        start, end, value = numbers
        first = max(0, math.floor(start * 1000 / SIGNAL_STEP_MS))
        last = min(steps, math.ceil(end * 1000 / SIGNAL_STEP_MS))
        for step in range(first, last):
            values[step] = value
    if all(value is None for value in values):
        return None
    return SignalSeries("heatmap", "audience", HEATMAP_PRODUCER, tuple(values))


def _message_text(renderer: dict[str, object]) -> str:
    runs = renderer.get("message", {})
    parts: list[str] = []
    for run in runs.get("runs", []) if isinstance(runs, dict) else []:
        if not isinstance(run, dict):
            continue
        if isinstance(run.get("text"), str):
            parts.append(run["text"])
        elif isinstance(run.get("emoji"), dict):
            emoji = run["emoji"]
            shortcuts = emoji.get("shortcuts") or [""]
            identifier = emoji.get("emojiId", "")
            parts.append(identifier if len(identifier) <= 2 else str(shortcuts[0]))
    return "".join(parts).strip()[:MAXIMUM_MESSAGE_LENGTH]


def parse_youtube_chat_replay(lines: Iterable[str]) -> list[ChatMessage]:
    """Text messages from yt-dlp's `live_chat` replay file (one JSON action per line). Chat is untrusted viewer
    text: it is only counted and quoted as evidence, never followed. Malformed lines are skipped."""
    messages: list[ChatMessage] = []
    for line in lines:
        try:
            action = json.loads(line)["replayChatItemAction"]
            offset_ms = int(action["videoOffsetTimeMsec"])
            items = action["actions"]
        except (ValueError, KeyError, TypeError):
            continue
        for item in items if isinstance(items, list) else []:
            renderer = (
                ((item.get("addChatItemAction") or {}).get("item") or {}).get(
                    "liveChatTextMessageRenderer"
                )
                if isinstance(item, dict)
                else None
            )
            if not isinstance(renderer, dict):
                continue
            text = _message_text(renderer)
            author = renderer.get("authorExternalChannelId")
            if text and isinstance(author, str) and offset_ms >= 0:
                messages.append(ChatMessage(offset_ms, author, text))
                if len(messages) >= MAXIMUM_CHAT_MESSAGES:
                    return messages
    return messages


def chat_series(
    messages: Sequence[ChatMessage],
    duration_ms: int,
    *,
    window_seconds: int = 10,
    hype_weight: float = 2.0,
    observed_until_ms: int | None = None,
    minimum_peak: float = 5.0,
) -> SignalSeries | None:
    """Distinct chatters reacting in the trailing window, per second. Each chatter counts once per window, and a
    chatter whose messages include a reaction counts `hype_weight`, so one spammer cannot make a spike. Noise is
    dropped first. Steps after `observed_until_ms` (a partial replay) are unavailable. Returns None without any
    usable message, since an empty chat is not a quiet one."""
    steps = math.ceil(duration_ms / SIGNAL_STEP_MS)
    per_step: list[dict[str, bool]] = [{} for _ in range(steps)]
    for message in messages:
        step = message.offset_ms // SIGNAL_STEP_MS
        if 0 <= step < steps and not CHAT_NOISE.search(message.text):
            hyped = bool(CHAT_HYPE.search(message.text))
            per_step[step][message.author] = per_step[step].get(message.author, False) or hyped
    if not any(per_step):
        return None
    observed_steps = steps if observed_until_ms is None else observed_until_ms // SIGNAL_STEP_MS
    values: list[float | None] = []
    for step in range(steps):
        if step >= observed_steps:
            values.append(None)
            continue
        window: dict[str, bool] = {}
        for earlier in per_step[max(0, step - window_seconds + 1) : step + 1]:
            for author, hyped in earlier.items():
                window[author] = window.get(author, False) or hyped
        values.append(sum(hype_weight if hyped else 1.0 for hyped in window.values()))
    return SignalSeries("chat", "audience", CHAT_PRODUCER, tuple(values), minimum_peak)


def chat_top_words(
    messages: Sequence[ChatMessage], start_ms: int, end_ms: int, count: int = 3
) -> list[str]:
    """The most repeated chat words in a window, as quoted evidence for review."""
    words: Counter[str] = Counter()
    for message in messages:
        if start_ms <= message.offset_ms < end_ms and not CHAT_NOISE.search(message.text):
            # A word repeated within one message counts once; first-seen order breaks ties.
            words.update(
                list(
                    dict.fromkeys(
                        word.casefold()
                        for word in CHAT_WORD.findall(message.text)
                        if word.casefold() not in CHAT_STOP_WORDS
                    )
                )
            )
    return [word for word, _ in words.most_common(count)]


def reaction_delay_ms(
    cause: SignalSeries,
    reaction: SignalSeries,
    *,
    maximum_delay_ms: int = 20_000,
    default_delay_ms: int = 6_000,
    minimum_overlap_steps: int = 120,
    minimum_correlation: float = 0.05,
) -> int:
    """How far a reaction signal trails its cause, found as the lag with the highest correlation between the two
    series over the steps both observed. Falls back to `default_delay_ms` when the overlap is too short or no
    lag correlates."""

    def correlation(lag: int) -> float | None:
        pairs = [
            (first, second)
            for first, second in zip(cause.values, reaction.values[lag:], strict=False)
            if first is not None and second is not None
        ]
        if len(pairs) < minimum_overlap_steps:
            return None
        left = [first for first, _ in pairs]
        right = [second for _, second in pairs]
        left_mean, right_mean = sum(left) / len(left), sum(right) / len(right)
        left_spread = math.sqrt(sum((value - left_mean) ** 2 for value in left))
        right_spread = math.sqrt(sum((value - right_mean) ** 2 for value in right))
        if not left_spread or not right_spread:
            return None
        covariance = sum((first - left_mean) * (second - right_mean) for first, second in pairs)
        return covariance / (left_spread * right_spread)

    best_lag, best = None, minimum_correlation
    for lag in range(maximum_delay_ms // SIGNAL_STEP_MS + 1):
        value = correlation(lag)
        if value is not None and value > best:
            best_lag, best = lag, value
    return default_delay_ms if best_lag is None else best_lag * SIGNAL_STEP_MS

import logging
import math
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from clip_factory.features.detection import (
    FUSION_PRODUCER,
    SIGNAL_STEP_MS,
    ChatMessage,
    FusedCandidate,
    FusionPolicy,
    SignalSeries,
    audio_rise_series,
    chat_series,
    chat_top_words,
    fuse_signals,
    heatmap_series,
    parse_youtube_chat_replay,
    reaction_delay_ms,
)
from clip_factory.features.providers import (
    ChatReplayFetcher,
    ProviderError,
    RecordedMedia,
    ReplayProgress,
)
from clip_factory.infrastructure.logging import log_event

Row = dict[str, Any]
logger = logging.getLogger(__name__)
YOUTUBE_PREFIX = "https://www.youtube.com/"
CHAT_WORDS_SHOWN = 3
# The recording page draws each signal as one lane across the whole recording; this many points is enough for a
# 1440px screen and keeps a 12-hour scan's lanes small.
LANE_POINTS = 600
LANE_DECIMALS = 2
LANE_UNITS = {"audio_rise": "dB", "heatmap": "replay share", "chat": "weighted chatters"}


@dataclass(frozen=True)
class SignalStatus:
    name: str
    family: str
    state: str
    reason: str | None = None
    producer: str | None = None
    detail: dict[str, object] = field(default_factory=dict)

    def as_json(self) -> Row:
        return {
            "name": self.name,
            "family": self.family,
            "producer": self.producer,
            "state": self.state,
            "reason": self.reason,
            **self.detail,
        }


@dataclass(frozen=True)
class AudienceSignals:
    heatmap: object = None
    chat: list[ChatMessage] | None = None
    # A partial replay stops here; chat after it was not observed.
    chat_observed_until_ms: int | None = None
    unavailable: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class FusedWindow:
    start_ms: int
    end_ms: int
    anchor_ms: int
    strength: float
    score: float
    evidence: Row
    signals: list[Row]


@dataclass(frozen=True)
class ScanFusion:
    windows: list[FusedWindow]
    kept: dict[tuple[int, int], FusedWindow]
    signals: list[Row]
    lanes: Row | None = None


def signal_lanes(series: Sequence[SignalSeries], scan_end_ms: int) -> Row:
    """Each signal downsampled to at most LANE_POINTS buckets on the recording timeline, keeping each bucket's
    peak so a short spike stays visible. A bucket with nothing observed stays null. Chat is already shifted back by
    its reaction delay, so its peaks line up with the moments they react to."""
    steps = max(1, math.ceil(scan_end_ms / SIGNAL_STEP_MS))
    per_bucket = max(1, math.ceil(steps / LANE_POINTS))
    lanes = []
    for item in series:
        values: list[float | None] = []
        for first in range(0, steps, per_bucket):
            observed = [
                value for value in item.values[first : first + per_bucket] if value is not None
            ]
            values.append(round(max(observed), LANE_DECIMALS) if observed else None)
        lanes.append(
            {
                "name": item.name,
                "family": item.family,
                "unit": LANE_UNITS.get(item.name, ""),
                "values": values,
            }
        )
    return {"step_ms": per_bucket * SIGNAL_STEP_MS, "lanes": lanes}


def gather_audience(
    url: str,
    recording: RecordedMedia,
    scratch_root: Path,
    fetch_chat: ChatReplayFetcher,
    *,
    byte_limit: int,
    timeout_seconds: int,
    progress: ReplayProgress | None = None,
) -> AudienceSignals:
    """Collects the audience signals a saved recording offers: YouTube's replay graph from the metadata already
    resolved, and the public chat replay when the recording was a live broadcast."""
    if not url.startswith(YOUTUBE_PREFIX):
        return AudienceSignals(
            unavailable={"heatmap": "unsupported_provider", "chat": "unsupported_provider"}
        )
    unavailable: dict[str, str] = {}
    if recording.heatmap is None:
        unavailable["heatmap"] = "no_heatmap"
    if not recording.was_live:
        unavailable["chat"] = "no_chat_replay"
        return AudienceSignals(recording.heatmap, unavailable=unavailable)
    scratch_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch_root, prefix="chat-") as scratch:
        try:
            replay = fetch_chat(url, Path(scratch), byte_limit, timeout_seconds, progress)
            with replay.path.open(encoding="utf-8", errors="replace") as lines:
                messages = parse_youtube_chat_replay(lines)
        except (ProviderError, OSError) as error:
            log_event(logger, logging.WARNING, "scan.chat.unavailable", reason=error)
            unavailable["chat"] = "fetch_failed"
            return AudienceSignals(recording.heatmap, unavailable=unavailable)
    if not messages:
        unavailable["chat"] = "no_chat_replay"
        return AudienceSignals(recording.heatmap, unavailable=unavailable)
    observed_until = None if replay.complete else max(message.offset_ms for message in messages)
    return AudienceSignals(recording.heatmap, messages, observed_until, unavailable)


def _audio_levels(level_rows: Sequence[Row], steps: int) -> list[float | None]:
    levels: list[float | None] = [None] * steps
    for row in level_rows:
        first = row["start_ms"] // SIGNAL_STEP_MS
        for offset, level in enumerate(row["levels"]):
            if 0 <= first + offset < steps:
                levels[first + offset] = float(level)
    return levels


def _covered_steps(coverage: Sequence[Sequence[int]]) -> int:
    return sum(math.ceil((end - start) / SIGNAL_STEP_MS) for start, end in coverage)


def _evidence(
    candidate: FusedCandidate,
    policy: FusionPolicy,
    rise_db: float | None,
    chat_words: list[str],
) -> Row:
    def strong(name: str) -> bool:
        contribution = candidate.contributions.get(name)
        return name in candidate.nominated_by or (
            contribution is not None and contribution.percentile >= policy.agreeing_percentile
        )

    parts: list[str] = []
    if strong("heatmap"):
        parts.append("Viewers replayed this part more than most of the recording")
    if strong("chat"):
        parts.append(f"Chat spiked ({', '.join(chat_words)})" if chat_words else "Chat spiked")
    if strong("audio_rise") and rise_db:
        parts.append(f"Audio rose {rise_db:.1f} dB above the recording's rolling baseline")
    return {
        "producer": FUSION_PRODUCER,
        "kind": "fused",
        "signals": len(candidate.nominated_by),
        "nominated_by": list(candidate.nominated_by),
        "agreeing_families": list(candidate.agreeing_families),
        "peak_rise_db": round(rise_db, 1) if rise_db else None,
        "chat_words": chat_words,
        "summary": "; ".join(parts) or "Several signals rose together",
    }


def fuse_scan(
    *,
    level_rows: Sequence[Row],
    coverage: Sequence[Sequence[int]],
    scan_end_ms: int,
    audience: AudienceSignals,
    keep: Sequence[tuple[int, int]],
    max_candidates: int,
    policy: FusionPolicy,
) -> ScanFusion | None:
    """Fuses a finished scan's audio with its audience signals into the candidate pool. Returns None when the scan
    covered audio that was never stored per second (a scan started before fusion existed), so its audio-only
    candidates stay as they are."""
    steps = math.ceil(scan_end_ms / SIGNAL_STEP_MS)
    levels = _audio_levels(level_rows, steps)
    observed = sum(level is not None for level in levels)
    # One missing second per chunk is the encoder shortfall the scanner already tolerates.
    if not observed or observed + len(coverage) + len(level_rows) < _covered_steps(coverage):
        return None

    audio = audio_rise_series(levels)
    series: list[SignalSeries] = [audio]
    statuses = [SignalStatus("audio_rise", "audio", "available", producer=audio.producer)]

    heat = heatmap_series(audience.heatmap, scan_end_ms) if audience.heatmap is not None else None
    if heat is not None:
        series.append(heat)
        statuses.append(SignalStatus("heatmap", "audience", "available", producer=heat.producer))
    else:
        reason = audience.unavailable.get("heatmap", "no_heatmap")
        statuses.append(SignalStatus("heatmap", "audience", "unavailable", reason))

    chat = (
        chat_series(audience.chat, scan_end_ms, observed_until_ms=audience.chat_observed_until_ms)
        if audience.chat
        else None
    )
    delay_ms = 0
    if chat is not None:
        delay_ms = reaction_delay_ms(audio, chat)
        series.append(chat.shifted_earlier(delay_ms))
        detail: dict[str, object] = {"reaction_delay_ms": delay_ms}
        if audience.chat_observed_until_ms is not None:
            detail["observed_until_ms"] = audience.chat_observed_until_ms
        statuses.append(SignalStatus("chat", "audience", "available", None, chat.producer, detail))
    else:
        reason = audience.unavailable.get("chat", "no_chat_replay")
        statuses.append(SignalStatus("chat", "audience", "unavailable", reason))

    fused = fuse_signals(
        series,
        scan_end_ms,
        replace(policy, max_candidates=max_candidates),
        keep=keep,
    )

    def window(candidate: FusedCandidate) -> FusedWindow:
        first, last = (
            candidate.start_ms // SIGNAL_STEP_MS,
            math.ceil(candidate.end_ms / SIGNAL_STEP_MS),
        )
        rises = [value for value in audio.values[first:last] if value is not None]
        rise_db = max(rises) if rises else None
        words = (
            chat_top_words(
                audience.chat,
                candidate.start_ms + delay_ms,
                candidate.end_ms + delay_ms,
                CHAT_WORDS_SHOWN,
            )
            if audience.chat
            else []
        )
        breakdown = [
            {
                "name": name,
                "family": item.family,
                "producer": item.producer,
                "percentile": item.percentile,
                "rank": item.rank,
                "contribution": round(item.score, 6),
                "nominated": item.nominated,
                "peak_ms": item.peak_ms,
            }
            for name, item in candidate.contributions.items()
        ]
        return FusedWindow(
            candidate.start_ms,
            candidate.end_ms,
            min(max(candidate.anchor_ms, candidate.start_ms), candidate.end_ms),
            rise_db or 0.0,
            round(candidate.score, 6),
            _evidence(candidate, policy, rise_db, words),
            breakdown,
        )

    kept_windows = set(keep)
    windows, kept = [], {}
    for candidate in fused:
        bounds = (candidate.start_ms, candidate.end_ms)
        if bounds in kept_windows:
            kept[bounds] = window(candidate)
        else:
            windows.append(window(candidate))
    return ScanFusion(
        windows, kept, [status.as_json() for status in statuses], signal_lanes(series, scan_end_ms)
    )

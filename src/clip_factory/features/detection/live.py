import math
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, field
from statistics import median
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from clip_factory.limits import SOURCE_WINDOW_MAX_MS

LIVE_SIGNAL_PRODUCER: Literal["rolling-audio-chat-v1"] = "rolling-audio-chat-v1"
LIVE_SCORE_PRODUCER = "live-rolling-rank-v1"
LIVE_SCORE_MEANING = (
    "signals over their own threshold plus their mean rolling percentile in this stream; "
    "not a highlight probability"
)
MILLISECONDS_PER_SECOND = 1000
ProposalKind = Literal["audio", "chat", "audio_chat"]


@dataclass(frozen=True)
class LiveSignalPolicy:
    baseline_seconds: int = 300
    warmup_seconds: int = 10
    minimum_audio_dbfs: float = -25.0
    audio_rise_db: float = 9.0
    preroll_ms: int = 20000
    postroll_ms: int = 25000
    cooldown_ms: int = 45000
    maximum_window_ms: int = SOURCE_WINDOW_MAX_MS
    # Held moments wait about one interval for ranking: room for an interval's worth at the cooldown, plus kept
    # ones waiting for the queue.
    maximum_pending: int = 20
    pending_age_seconds: int = 600
    # Distinct chatters in the trailing window, compared with the median of the chat baseline.
    minimum_chatters: float = 5.0
    chat_rise: float = 3.0
    # Chat reacts after the moment it reacts to; measured on replays, used as is on live streams.
    chat_reaction_delay_ms: int = 6000
    # How long analysis waits for chat to catch up before going on without it.
    chat_wait_ms: int = 45000
    # Moments are held, then the best ones in each interval kept within the hourly limit.
    selection_interval_ms: int = 300_000
    default_clips_per_hour: int = 6

    def __post_init__(self) -> None:
        if not 1 <= self.warmup_seconds <= self.baseline_seconds <= 300:
            raise ValueError("Invalid bounded baseline")
        if not 0 < self.audio_rise_db <= 100 or not -100 <= self.minimum_audio_dbfs <= 0:
            raise ValueError("Invalid audio thresholds")
        if min(self.preroll_ms, self.postroll_ms, self.cooldown_ms) < 0:
            raise ValueError("Invalid candidate timing")
        if (
            not 0
            < self.preroll_ms + self.postroll_ms
            <= self.maximum_window_ms
            <= SOURCE_WINDOW_MAX_MS
        ):
            raise ValueError("Candidate exceeds bounded source duration")
        if not 1 <= self.maximum_pending <= 100 or not 1 <= self.pending_age_seconds <= 3600:
            raise ValueError("Invalid pending window bounds")
        if self.minimum_chatters <= 0 or self.chat_rise <= 1:
            raise ValueError("Invalid chatter thresholds")
        if not 0 <= self.chat_reaction_delay_ms <= 60_000 or not 0 <= self.chat_wait_ms <= 300_000:
            raise ValueError("Invalid chat timing")
        if (
            not 60_000 <= self.selection_interval_ms <= 3_600_000
            or not 1 <= self.default_clips_per_hour <= 60
        ):
            raise ValueError("Invalid selection policy")


class LiveSignalState(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    producer: Literal["rolling-audio-chat-v1"] = LIVE_SIGNAL_PRODUCER
    epoch: int = Field(default=-1, ge=-1)
    through_ms: int = Field(default=0, ge=0)
    processed_end_ms: int = Field(default=0, ge=0)
    audio_baseline: list[float] = Field(default_factory=list, max_length=300)
    chat_baseline: list[float] = Field(default_factory=list, max_length=300)
    # Session time up to which the held moments have been ranked and kept or dropped.
    selection_through_ms: int | None = Field(default=None, ge=0)
    last_proposal_ms: int | None = Field(default=None, ge=0)
    active_key: str | None = Field(default=None, max_length=200)
    active_start_ms: int = Field(default=0, ge=0)
    active_end_ms: int = Field(default=0, ge=0)
    last_issue: str | None = Field(default=None, max_length=200)


@dataclass(frozen=True)
class SignalProposal:
    at_ms: int
    start_ms: int
    end_ms: int
    kind: ProposalKind
    strength: float
    producer: str = LIVE_SIGNAL_PRODUCER
    semantics: str = "relative change in this source; not highlight probability"
    # Rank within this stream across every signal observed at this second.
    score: float = 0.0
    audio_percentile: float | None = None
    chat_percentile: float | None = None
    chat_observed: bool = False


class LiveMomentDetector(Protocol):
    def consume_audio(
        self, state: LiveSignalState, epoch: int, start_ms: int, levels: list[float]
    ) -> list[SignalProposal]: ...

    def consume(
        self,
        state: LiveSignalState,
        epoch: int,
        start_ms: int,
        levels: list[float],
        chatters: Sequence[float | None],
    ) -> list[SignalProposal]: ...


def _percentile(baseline: list[float], value: float) -> float:
    ordered = sorted(baseline)
    return bisect_left(ordered, value) / len(ordered)


@dataclass
class RollingMomentDetector:
    policy: LiveSignalPolicy = field(default_factory=LiveSignalPolicy)

    def consume_audio(
        self, state: LiveSignalState, epoch: int, start_ms: int, levels: list[float]
    ) -> list[SignalProposal]:
        return self.consume(state, epoch, start_ms, levels, [None] * len(levels))

    def consume(
        self,
        state: LiveSignalState,
        epoch: int,
        start_ms: int,
        levels: list[float],
        chatters: Sequence[float | None],
    ) -> list[SignalProposal]:
        """One second at a time: audio rising over its rolling median, and distinct chatters rising over theirs.
        Either signal over its threshold proposes the second; the score ranks it by how many signals agreed and
        how high each sits in its own rolling baseline. A second without chat is unobserved, not quiet."""
        if (
            start_ms < 0
            or epoch < 0
            or len(levels) > self.policy.maximum_window_ms // MILLISECONDS_PER_SECOND
            or len(chatters) != len(levels)
        ):
            raise ValueError("Invalid bounded audio batch")
        if not all(math.isfinite(value) and -200 <= value <= 20 for value in levels):
            raise ValueError("Invalid audio energy")
        if not all(value is None or (math.isfinite(value) and value >= 0) for value in chatters):
            raise ValueError("Invalid chat activity")
        if state.epoch != epoch or start_ms > state.through_ms + MILLISECONDS_PER_SECOND:
            state.audio_baseline = []
            state.active_key = None
            state.epoch = epoch
            state.through_ms = start_ms
        proposals = []
        warm = self.policy.warmup_seconds
        for offset, (level, chat) in enumerate(zip(levels, chatters, strict=True)):
            at_ms = start_ms + offset * MILLISECONDS_PER_SECOND
            if at_ms < state.through_ms:
                continue
            audio_percentile = chat_percentile = None
            rise = ratio = 0.0
            audio_up = chat_up = False
            if len(state.audio_baseline) >= warm:
                rise = level - median(state.audio_baseline)
                audio_percentile = _percentile(state.audio_baseline, level)
                audio_up = (
                    level >= self.policy.minimum_audio_dbfs and rise >= self.policy.audio_rise_db
                )
            if chat is not None and len(state.chat_baseline) >= warm:
                ratio = chat / max(1.0, median(state.chat_baseline))
                chat_percentile = _percentile(state.chat_baseline, chat)
                chat_up = chat >= self.policy.minimum_chatters and ratio >= self.policy.chat_rise
            if audio_up or chat_up:
                percentiles = [
                    value for value in (audio_percentile, chat_percentile) if value is not None
                ]
                kind: ProposalKind = (
                    "audio_chat" if audio_up and chat_up else "audio" if audio_up else "chat"
                )
                proposals.append(
                    self._proposal(
                        at_ms,
                        kind,
                        rise if audio_up else ratio,
                        score=audio_up + chat_up + sum(percentiles) / len(percentiles),
                        audio_percentile=audio_percentile,
                        chat_percentile=chat_percentile,
                        chat_observed=chat is not None,
                    )
                )
            state.audio_baseline = [*state.audio_baseline, level][-self.policy.baseline_seconds :]
            if chat is not None:
                state.chat_baseline = [*state.chat_baseline, chat][-self.policy.baseline_seconds :]
            state.through_ms = at_ms + MILLISECONDS_PER_SECOND
        return proposals

    def _proposal(
        self,
        at_ms: int,
        kind: ProposalKind,
        strength: float,
        *,
        score: float = 0.0,
        audio_percentile: float | None = None,
        chat_percentile: float | None = None,
        chat_observed: bool = False,
    ) -> SignalProposal:
        return SignalProposal(
            at_ms=at_ms,
            start_ms=max(0, at_ms - self.policy.preroll_ms),
            end_ms=at_ms + self.policy.postroll_ms,
            kind=kind,
            strength=strength,
            score=score,
            audio_percentile=audio_percentile,
            chat_percentile=chat_percentile,
            chat_observed=chat_observed,
        )

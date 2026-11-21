import math
from dataclasses import dataclass, field
from statistics import median
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from clip_factory.limits import SOURCE_WINDOW_MAX_MS

LIVE_SIGNAL_PRODUCER: Literal["rolling-audio-chat-v1"] = "rolling-audio-chat-v1"
MILLISECONDS_PER_SECOND = 1000


@dataclass(frozen=True)
class LiveSignalPolicy:
    baseline_seconds: int = 300
    warmup_seconds: int = 10
    minimum_audio_dbfs: float = -25.0
    audio_rise_db: float = 9.0
    chat_window_seconds: int = 10
    minimum_chat_messages: int = 5
    chat_multiplier: float = 3.0
    preroll_ms: int = 20000
    postroll_ms: int = 25000
    cooldown_ms: int = 45000
    maximum_window_ms: int = SOURCE_WINDOW_MAX_MS
    maximum_pending: int = 10
    pending_age_seconds: int = 600

    def __post_init__(self) -> None:
        if not 1 <= self.warmup_seconds <= self.baseline_seconds <= 300:
            raise ValueError("Invalid bounded baseline")
        if not 1 <= self.chat_window_seconds <= self.baseline_seconds:
            raise ValueError("Invalid chat window")
        if not 0 < self.audio_rise_db <= 100 or not -100 <= self.minimum_audio_dbfs <= 0:
            raise ValueError("Invalid audio thresholds")
        if self.chat_multiplier <= 1 or self.minimum_chat_messages < 1:
            raise ValueError("Invalid chat thresholds")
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


class LiveSignalState(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)
    producer: Literal["rolling-audio-chat-v1"] = LIVE_SIGNAL_PRODUCER
    epoch: int = Field(default=-1, ge=-1)
    through_ms: int = Field(default=0, ge=0)
    processed_end_ms: int = Field(default=0, ge=0)
    audio_baseline: list[float] = Field(default_factory=list, max_length=300)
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
    kind: Literal["audio", "chat"]
    strength: float
    producer: str = LIVE_SIGNAL_PRODUCER
    semantics: str = "relative change in this source; not highlight probability"


class LiveMomentDetector(Protocol):
    def consume_audio(
        self, state: LiveSignalState, epoch: int, start_ms: int, levels: list[float]
    ) -> list[SignalProposal]: ...


@dataclass
class RollingMomentDetector:
    policy: LiveSignalPolicy = field(default_factory=LiveSignalPolicy)

    def consume_audio(
        self, state: LiveSignalState, epoch: int, start_ms: int, levels: list[float]
    ) -> list[SignalProposal]:
        if (
            start_ms < 0
            or epoch < 0
            or len(levels) > self.policy.maximum_window_ms // MILLISECONDS_PER_SECOND
        ):
            raise ValueError("Invalid bounded audio batch")
        if not all(math.isfinite(value) and -200 <= value <= 20 for value in levels):
            raise ValueError("Invalid audio energy")
        if state.epoch != epoch or start_ms > state.through_ms + MILLISECONDS_PER_SECOND:
            state.audio_baseline = []
            state.active_key = None
            state.epoch = epoch
            state.through_ms = start_ms
        proposals = []
        for offset, level in enumerate(levels):
            at_ms = start_ms + offset * MILLISECONDS_PER_SECOND
            if at_ms < state.through_ms:
                continue
            if len(state.audio_baseline) >= self.policy.warmup_seconds:
                rise = level - median(state.audio_baseline)
                if level >= self.policy.minimum_audio_dbfs and rise >= self.policy.audio_rise_db:
                    proposals.append(self._proposal(at_ms, "audio", rise))
            state.audio_baseline = [*state.audio_baseline, level][-self.policy.baseline_seconds :]
            state.through_ms = at_ms + MILLISECONDS_PER_SECOND
        return proposals

    def propose_chat(
        self, at_ms: int, recent_messages: int, baseline_messages_per_second: float
    ) -> SignalProposal | None:
        if (
            at_ms < 0
            or recent_messages < 0
            or not math.isfinite(baseline_messages_per_second)
            or baseline_messages_per_second < 0
        ):
            raise ValueError("Invalid chat measurements")
        expected = max(1.0, baseline_messages_per_second * self.policy.chat_window_seconds)
        ratio = recent_messages / expected
        if (
            recent_messages >= self.policy.minimum_chat_messages
            and ratio >= self.policy.chat_multiplier
        ):
            return self._proposal(at_ms, "chat", ratio)
        return None

    def _proposal(
        self, at_ms: int, kind: Literal["audio", "chat"], strength: float
    ) -> SignalProposal:
        return SignalProposal(
            at_ms=at_ms,
            start_ms=max(0, at_ms - self.policy.preroll_ms),
            end_ms=at_ms + self.policy.postroll_ms,
            kind=kind,
            strength=strength,
        )

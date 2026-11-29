from dataclasses import asdict, dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from clip_factory.features.detection import (
    FUSION_MEANING,
    FUSION_PRODUCER,
    LIVE_SIGNAL_PRODUCER,
    FusionPolicy,
    LiveSignalPolicy,
)
from clip_factory.features.editorial import MODEL_PATTERN
from clip_factory.features.processing import (
    SMALLEST_WEBCAM_SIDE,
    ClipLayoutPreference,
    NormalizedRectangle,
)
from clip_factory.features.providers import SourceQuality, canonical_recording_url

ScanState = Literal[
    "queued", "scanning", "ready", "no_candidates", "partial", "failed", "cancelled"
]
ACTIVE_SCAN_STATES = frozenset({"queued", "scanning"})
MAXIMUM_PICKS_PER_REQUEST = 50
DEFAULT_PAGE_SIZE = 50
MAXIMUM_PAGE_SIZE = 100
MILLISECONDS_PER_SECOND = 1000
MAXIMUM_NAME_LENGTH = 120


def _scan_detector_policy() -> LiveSignalPolicy:
    # Manual scans favor recall: a smaller rise than live capture proposes a candidate, and
    # overlapping proposals merge into one window instead of being suppressed by a cooldown.
    return LiveSignalPolicy(audio_rise_db=6.0, cooldown_ms=0)


@dataclass(frozen=True)
class ScanPolicy:
    chunk_ms: int = 300_000
    max_recording_ms: int = 12 * 60 * 60 * 1000
    max_scan_seconds: int = 3 * 60 * 60
    max_consecutive_failures: int = 3
    lease_seconds: int = 600
    chunk_byte_limit: int = 32 * 1024 * 1024
    detector: LiveSignalPolicy = field(default_factory=_scan_detector_policy)
    fusion: FusionPolicy = field(default_factory=FusionPolicy)
    # The chat replay download stays inside one lease period; a slower replay is used as far as it arrived.
    chat_replay_timeout_seconds: int = 480
    chat_replay_byte_limit: int = 256 * 1024 * 1024

    def __post_init__(self) -> None:
        if self.chunk_ms <= 0 or self.chunk_ms % MILLISECONDS_PER_SECOND:
            raise ValueError("Scan chunks must be a positive number of whole seconds")
        if min(self.max_recording_ms, self.max_scan_seconds, self.lease_seconds) <= 0:
            raise ValueError("Scan limits must be positive")
        if self.max_consecutive_failures < 1 or self.chunk_byte_limit <= 0:
            raise ValueError("Scan failure and scratch limits must be positive")
        if not 0 < self.chat_replay_timeout_seconds < self.lease_seconds:
            raise ValueError("Chat replay downloads must finish within one scan lease")
        if self.chat_replay_byte_limit <= 0:
            raise ValueError("Chat replay byte limit must be positive")

    def descriptor(self) -> dict[str, object]:
        # The audio detector proposes candidates while the scan runs; the fusion stage rebuilds the pool from
        # every available signal when it finishes.
        return {
            "id": FUSION_PRODUCER,
            "semantics": FUSION_MEANING,
            "chunk_ms": self.chunk_ms,
            "policy": asdict(self.fusion),
            "audio": {
                "id": LIVE_SIGNAL_PRODUCER,
                "semantics": "relative audio rise within this recording; not highlight probability",
                "policy": asdict(self.detector),
            },
        }


class ScanLeaseLost(RuntimeError):
    """The scan was cancelled or another scanner took over its lease."""


class ScanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    url: str = Field(min_length=1, max_length=2000)
    model: str = Field(pattern=MODEL_PATTERN)
    name: str | None = Field(default=None, max_length=MAXIMUM_NAME_LENGTH)
    # None follows the owner's setting when the scan is created.
    quality: SourceQuality | None = None

    @field_validator("url")
    @classmethod
    def canonical_url(cls, value: str) -> str:
        return canonical_recording_url(value)

    @field_validator("name")
    @classmethod
    def trimmed_name(cls, value: str | None) -> str | None:
        return _trimmed(value)


class RenameCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # Null clears the name, so the recording falls back to its creator.
    name: str | None = Field(max_length=MAXIMUM_NAME_LENGTH)

    @field_validator("name")
    @classmethod
    def trimmed_name(cls, value: str | None) -> str | None:
        return _trimmed(value)


class ClipLayoutCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    layout: ClipLayoutPreference | None


class WebcamBoxCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # The owner's webcam box for every clip of the recording, normalized to the video frame. Null clears it, so the
    # next clip's detection can fill it again.
    box: NormalizedRectangle | None

    @field_validator("box")
    @classmethod
    def visible_box(cls, value: NormalizedRectangle | None) -> NormalizedRectangle | None:
        if value is not None and (
            value.width < SMALLEST_WEBCAM_SIDE or value.height < SMALLEST_WEBCAM_SIDE
        ):
            raise ValueError("Webcam box is too small")
        return value


def _trimmed(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


class ScanStreamerCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    profile_id: str | None = Field(min_length=1, max_length=200)


class RescanCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # `auto` keeps audio already scanned when its per-second levels were stored, finishing any unscanned part and
    # ranking again; otherwise it starts over. `full` always starts over.
    mode: Literal["auto", "full"] = "auto"
    model: str | None = Field(default=None, pattern=MODEL_PATTERN)


class PickCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    candidate_ids: list[int] = Field(min_length=1, max_length=MAXIMUM_PICKS_PER_REQUEST)


@dataclass
class CandidateWindow:
    start_ms: int
    end_ms: int
    anchor_ms: int
    strength: float
    signals: int
    id: int | None = None

    def evidence(self) -> dict[str, object]:
        return {
            "producer": LIVE_SIGNAL_PRODUCER,
            "kind": "audio",
            "peak_rise_db": round(self.strength, 1),
            "signals": self.signals,
            "summary": f"Audio rose {self.strength:.1f} dB above the recording's rolling baseline",
        }


def preview_url(recording_url: str, start_ms: int) -> str:
    seconds = start_ms // MILLISECONDS_PER_SECOND
    if recording_url.startswith("https://www.twitch.tv/"):
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{recording_url}?t={hours}h{minutes}m{seconds}s"
    return f"{recording_url}&t={seconds}s"

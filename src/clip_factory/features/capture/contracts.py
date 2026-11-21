from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

MILLISECONDS_PER_SECOND = 1000
SEGMENT_GAP_TOLERANCE_MS = 250
MEDIA_TIMEOUT_SECONDS = 60


class CapturePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    segment_seconds: int = Field(default=15, ge=1, le=60)
    rolling_seconds: int = Field(default=600, ge=30, le=3600)
    max_bytes: int = Field(default=2 * 1024**3, ge=1024**2)
    max_segment_bytes: int = Field(default=256 * 1024**2, ge=1024**2)
    max_pending_windows: int = Field(default=25, ge=1, le=1000)
    max_window_seconds: int = Field(default=120, ge=1, le=120)
    window_max_age_seconds: int = Field(default=900, ge=30, le=86400)
    shutdown_seconds: int = Field(default=10, ge=1, le=30)

    @model_validator(mode="after")
    def validate_budget(self) -> "CapturePolicy":
        if self.max_segment_bytes > self.max_bytes:
            raise ValueError("Segment budget must not exceed capture budget")
        return self


def session_key(value: str) -> str:
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ValueError("Capture session must be a UUID") from error
    return str(parsed)


def validate_input(value: str | Path) -> None:
    if isinstance(value, Path):
        if not value.is_file():
            raise ValueError("Local capture fixture is unavailable")
        return
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or len(value) > 16384
    ):
        raise ValueError("Unsupported media transport")


@dataclass(frozen=True, repr=False)
class MediaInputs:
    video_url: str | Path
    audio_url: str | Path | None = None

    def __post_init__(self) -> None:
        validate_input(self.video_url)
        if self.audio_url is not None:
            validate_input(self.audio_url)


@dataclass(frozen=True)
class ClosedSegment:
    session_id: str
    epoch: int
    sequence: int
    start_ms: int
    end_ms: int
    path: Path
    anchor_utc: datetime
    size_bytes: int

    @property
    def key(self) -> str:
        return f"{self.epoch}:{self.sequence}"

    def __post_init__(self) -> None:
        session_key(self.session_id)
        if (
            self.epoch < 0
            or self.sequence < 0
            or self.start_ms < 0
            or self.end_ms <= self.start_ms
            or self.size_bytes <= 0
            or self.anchor_utc.tzinfo is None
        ):
            raise ValueError("Invalid closed capture segment")


class ProcessHandle(Protocol):
    def close(self) -> None: ...


class CaptureError(RuntimeError):
    """Sanitized capture failure without transport credentials or playback URLs."""


class CapturePressure(CaptureError):
    pass


class CaptureLeaseLost(CaptureError):
    pass


class WindowUnavailable(CaptureError):
    pass

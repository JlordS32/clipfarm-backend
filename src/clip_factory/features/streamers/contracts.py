from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from clip_factory.features.editorial import MODEL_PATTERN


class WatchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: Literal["youtube", "twitch"]
    channel_id: str = Field(min_length=1, max_length=200)
    creator: str = Field(min_length=1, max_length=200)
    model: str = Field(pattern=MODEL_PATTERN)
    enabled: bool = Field(default=True, strict=True)
    candidate_enabled: bool = Field(default=True, strict=True)
    allowed_categories: tuple[str, ...] = ()
    online_poll_seconds: int = Field(default=60, ge=5, le=3600, strict=True)
    offline_confirmations: int = Field(default=2, ge=1, le=10, strict=True)
    transition_grace_seconds: int = Field(default=120, ge=0, le=3600, strict=True)
    stale_after_seconds: int = Field(default=180, ge=10, le=7200, strict=True)

    @field_validator("channel_id")
    @classmethod
    def normalized_handle(cls, value: str) -> str:
        return value.casefold() if value.startswith("@") else value

    @model_validator(mode="after")
    def canonical_identity(self) -> WatchConfig:
        pattern = r"(?:UC[A-Za-z0-9_-]{22}|@[A-Za-z0-9_.-]{1,100})"
        if self.provider == "twitch":
            pattern = r"[a-z0-9_]{1,25}"
        if re.fullmatch(pattern, self.channel_id) is None:
            raise ValueError("Use a canonical YouTube channel ID/handle or lowercase Twitch login")
        if len(self.allowed_categories) > 20 or any(
            not category.strip() or len(category) > 200 for category in self.allowed_categories
        ):
            raise ValueError("Category policy must contain at most 20 bounded names")
        if not self.creator.strip() or not self.model.strip():
            raise ValueError("Creator and model must not be blank")
        return self


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    state: Literal["live", "offline", "unknown"]
    broadcast_id: str | None = Field(default=None, min_length=1, max_length=200)
    original_url: str | None = Field(default=None, max_length=2000)
    category: str | None = Field(default=None, max_length=200)
    title: str | None = Field(default=None, max_length=500)
    chat_state: Literal["available", "unavailable", "unknown"] = "unknown"
    reason: str = Field(default="provider_observation", pattern=r"^[a-z0-9_]{1,100}$")
    viewers: int | None = Field(default=None, ge=0)
    started_at: datetime | None = None

    @field_validator("original_url")
    @classmethod
    def public_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.hostname
            not in {"www.youtube.com", "youtube.com", "www.twitch.tv", "twitch.tv"}
            or parsed.fragment
            or parsed.port is not None
        ):
            raise ValueError("Observation URL must be a public provider page")
        if parsed.hostname in {"youtube.com", "www.youtube.com"}:
            query = parse_qs(parsed.query, keep_blank_values=True)
            if (
                parsed.path != "/watch"
                or set(query) != {"v"}
                or len(query["v"]) != 1
                or re.fullmatch(r"[A-Za-z0-9_-]{1,200}", query["v"][0]) is None
            ):
                raise ValueError(
                    "YouTube provenance must use a public watch URL with only its video ID"
                )
        elif parsed.query or re.fullmatch(r"/[a-z0-9_]{1,25}", parsed.path) is None:
            raise ValueError("Twitch provenance must use a public channel URL")
        return value

    @model_validator(mode="after")
    def live_identity(self) -> Observation:
        if self.state == "live" and (self.broadcast_id is None or self.original_url is None):
            raise ValueError("Live observations require broadcast identity and public URL")
        return self


class ObserverPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    leadership_seconds: int = Field(default=120, ge=10, le=3600)
    recorder_lease_seconds: int = Field(default=120, ge=10, le=3600)
    recorder_capacity: int = Field(default=1, ge=1, le=64)
    node_capacity: int = Field(default=1, ge=1, le=64)
    max_watches: int = Field(default=100, ge=1, le=10000)
    maximum_backoff_seconds: int = Field(default=900, ge=10, le=7200)


class OwnershipLost(RuntimeError):
    pass


@dataclass(frozen=True)
class GateDecision:
    """Whether a live stream is recorded, why, and the rule behind it, kept with the recording."""

    record: bool
    reason: str
    rule: dict[str, Any] | None = None


# Decides for a watch's profile, inside the observation's transaction; None leaves the watch's own setting.
CaptureGate = Callable[[Any, str, str, Observation, datetime], GateDecision | None]

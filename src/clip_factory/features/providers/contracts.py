from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from urllib.parse import urlsplit

ObservationState = Literal["live", "offline", "unknown"]
ChatAvailability = Literal["available", "unavailable", "unknown"]
MAXIMUM_PLAYBACK_URL_LENGTH = 16384


@dataclass(frozen=True)
class ChannelIdentity:
    provider: Literal["youtube", "twitch"]
    channel_id: str
    handle: str | None = None
    name: str | None = None
    avatar_url: str | None = None


@dataclass(frozen=True)
class ProviderObservation:
    state: ObservationState
    broadcast_id: str | None = None
    original_url: str | None = None
    category: str | None = None
    chat_state: ChatAvailability = "unavailable"
    reason: str = "observed"
    title: str | None = None
    viewers: int | None = None
    started_at: datetime | None = None


@dataclass(frozen=True)
class ResolvedMedia:
    broadcast_id: str
    original_url: str
    video_url: str = field(repr=False)
    audio_url: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        for value in (self.video_url, self.audio_url):
            if value is None:
                continue
            try:
                parsed = urlsplit(value)
                valid = (
                    len(value) <= MAXIMUM_PLAYBACK_URL_LENGTH
                    and parsed.scheme == "https"
                    and parsed.hostname is not None
                    and parsed.username is None
                    and parsed.password is None
                    and not any(ord(character) < 32 for character in value)
                )
            except ValueError:
                valid = False
            if not valid:
                raise ValueError("Invalid runtime playback URL")


@dataclass(frozen=True)
class ChatEvent:
    event_id: str
    timestamp_ms: int

    def __post_init__(self) -> None:
        if not self.event_id or self.timestamp_ms < 0:
            raise ValueError("Chat events need identity and a nonnegative source timestamp")


@dataclass(frozen=True)
class ChatBatch:
    availability: ChatAvailability
    events: tuple[ChatEvent, ...] = ()
    reason: str = "observed"


class StreamProvider(Protocol):
    def observe(self, channel_id: str) -> ProviderObservation: ...

    def resolve(self, channel_id: str, broadcast_id: str) -> ResolvedMedia: ...


class ChatSource(Protocol):
    def poll(self) -> ChatBatch: ...


class UnavailableChatSource:
    def poll(self) -> ChatBatch:
        return ChatBatch("unavailable", reason="anonymous_live_chat_not_configured")


class ProviderError(RuntimeError):
    """A bounded public reason code, without transport responses or playback URLs."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)

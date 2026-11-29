from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

ClientMode = Literal["clipfarm", "own"]
Visibility = Literal["private", "unlisted", "public"]
PublicationState = Literal[
    "queued", "uploading", "processing", "published", "failed", "cancelled", "unconfirmed"
]
ACTIVE_STATES: tuple[PublicationState, ...] = ("queued", "uploading", "processing")

# YouTube's own limits for a video's snippet.
TITLE_MAXIMUM = 100
DESCRIPTION_MAXIMUM = 5000
TAGS_TOTAL_MAXIMUM = 500
TAG_MAXIMUM = 100
TAG_COUNT_MAXIMUM = 30
# YouTube refuses angle brackets in titles, descriptions and tags.
FORBIDDEN_CHARACTERS = frozenset("<>")
GAMING_CATEGORY = "20"


def _clean_text(value: str, label: str) -> str:
    clean = value.strip()
    if FORBIDDEN_CHARACTERS & set(clean):
        raise ValueError(f"{label} cannot contain < or >")
    return clean


class VideoMetadata(BaseModel):
    """What is sent with an upload. It is owner input to a third party, so YouTube's limits are checked here."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1, max_length=TITLE_MAXIMUM)
    description: str = Field(default="", max_length=DESCRIPTION_MAXIMUM)
    tags: tuple[str, ...] = Field(default=(), max_length=TAG_COUNT_MAXIMUM)
    visibility: Visibility = "private"
    category_id: str = GAMING_CATEGORY

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        clean = _clean_text(value, "The title")
        if not clean:
            raise ValueError("The title is required")
        return clean

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str) -> str:
        return _clean_text(value, "The description")

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        tags = tuple(dict.fromkeys(_clean_text(tag, "A tag") for tag in value if tag.strip()))
        if any(len(tag) > TAG_MAXIMUM for tag in tags):
            raise ValueError(f"Each tag must be {TAG_MAXIMUM} characters or fewer")
        # YouTube counts a tag with a space as if it were quoted.
        if sum(len(tag) + (2 if " " in tag else 0) for tag in tags) > TAGS_TOTAL_MAXIMUM:
            raise ValueError(f"Tags must add up to {TAGS_TOTAL_MAXIMUM} characters or fewer")
        return tags


class ChannelDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    visibility: Visibility = "private"
    # {caption}, {hashtags}, {title}, {creator} and {source_url} are filled in; the credit line follows it.
    description_template: str = Field(default="{caption}\n\n#Shorts {hashtags}", max_length=2000)
    tags: tuple[str, ...] = Field(default=(), max_length=TAG_COUNT_MAXIMUM)


@dataclass(frozen=True)
class OAuthClient:
    """The OAuth client of one Google Cloud project. Desktop clients' secrets are not confidential to Google."""

    client_id: str
    client_secret: str = field(repr=False)
    mode: ClientMode
    # Names the project whose daily quota uploads spend, without revealing the client ID.
    key: str


@dataclass(frozen=True)
class ConnectedChannel:
    channel_id: str
    title: str
    avatar_url: str | None
    refresh_token: str = field(repr=False)
    # Google limits the sign-in to 7 days while the OAuth app is in Testing; None when it set no limit.
    sign_in_expires_at: datetime | None = None


@dataclass(frozen=True)
class AccessToken:
    value: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True)
class UploadProgress:
    """How far an upload session has got: bytes the provider holds, or the finished video."""

    received_bytes: int
    video_id: str | None = None


@dataclass(frozen=True)
class VideoStatus:
    processed: bool
    privacy: str
    # Set when YouTube rejected or failed the upload, in its own words (for example "duplicate").
    failure: str | None = None
    # False when YouTube lists no such video, for example right after upload or once deleted.
    found: bool = True


class PublishingError(Exception):
    """A provider answer the owner can act on. The message never carries a token or session URL."""

    code = "publishing_failed"


class Refused(PublishingError):
    """The provider refused this request for good, such as invalid metadata. Retrying unchanged will not help."""

    code = "refused"


class ReconnectRequired(PublishingError):
    code = "reconnect_required"


class QuotaExceeded(PublishingError):
    code = "quota_exceeded"


class SessionExpired(PublishingError):
    code = "session_expired"


class Unavailable(PublishingError):
    """A network failure or provider outage: safe to try again later."""

    code = "unavailable"


class Publisher(Protocol):
    """One video platform. YouTube is the first; others plug in without changing the queue or Night Studio."""

    def connect_url(
        self, client: OAuthClient, redirect_uri: str, state: str, challenge: str
    ) -> str: ...

    def complete(
        self, client: OAuthClient, redirect_uri: str, code: str, verifier: str
    ) -> ConnectedChannel: ...

    def access_token(self, client: OAuthClient, refresh_token: str) -> AccessToken: ...

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str: ...

    def send_chunk(
        self, session_url: str, file: Path, start: int, size_bytes: int, chunk_bytes: int
    ) -> UploadProgress: ...

    def resume(self, session_url: str, size_bytes: int) -> UploadProgress: ...

    def status(self, token: str, video_id: str) -> VideoStatus: ...

    def revoke(self, refresh_token: str) -> None: ...

    def check_client(self, client_id: str, client_secret: str) -> None: ...

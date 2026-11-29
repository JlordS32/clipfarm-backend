from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

ClientMode = Literal["clipfarm", "own"]
# Where a clip can go, and which sign-in connects it: one Meta sign-in brings Facebook Pages and the Instagram
# accounts linked to them.
Provider = Literal["youtube", "tiktok", "facebook", "instagram"]
SignInProvider = Literal["youtube", "tiktok", "meta"]
PROVIDER_LABELS: dict[str, str] = {
    "youtube": "YouTube",
    "tiktok": "TikTok",
    "facebook": "Facebook",
    "instagram": "Instagram",
    "meta": "Meta",
}
SIGN_IN_FOR: dict[str, SignInProvider] = {
    "youtube": "youtube",
    "tiktok": "tiktok",
    "facebook": "meta",
    "instagram": "meta",
}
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
    # What the runner signs in with later: a refresh token, or a long-lived token for Meta.
    refresh_token: str = field(repr=False)
    # Google limits the sign-in to 7 days while the OAuth app is in Testing; None when it set no limit.
    sign_in_expires_at: datetime | None = None
    provider: Provider = "youtube"


@dataclass(frozen=True)
class AccessToken:
    value: str = field(repr=False)
    expires_at: datetime
    # TikTok hands out a new refresh token on every refresh; it replaces the stored one.
    refresh_token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class UploadProgress:
    """How far an upload session has got: bytes the provider holds, or the finished video."""

    received_bytes: int
    video_id: str | None = None


@dataclass(frozen=True)
class VideoStatus:
    processed: bool
    privacy: str
    # Set when the platform rejected or failed the upload, in its own words (for example "duplicate").
    failure: str | None = None
    # False when the platform lists no such video, for example right after upload or once deleted.
    found: bool = True
    # The failure said for the owner, when the platform's own words need no translation.
    failure_message: str | None = None
    # The published post's own ID when it differs from the upload's (an Instagram container becomes media).
    video_id: str | None = None
    url: str | None = None
    # False while a platform that publishes in a separate step has not done so; None when it does not say.
    published: bool | None = None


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


class ChannelLimitReached(PublishingError):
    """The platform's own limit on how much one channel may upload, separate from the app's quota. It belongs to
    that channel alone and YouTube does not say when it resets."""

    code = "channel_upload_limit"


class SessionExpired(PublishingError):
    code = "session_expired"


class OutcomeUnknown(PublishingError):
    """A step that publishes the post failed in a way that cannot prove whether the post went out."""

    code = "outcome_unknown"


class Unavailable(PublishingError):
    """A network failure or provider outage: safe to try again later."""

    code = "unavailable"


class SignIn(Protocol):
    """How the owner connects accounts on one platform. A sign-in may connect several channels."""

    def connect_url(
        self, client: OAuthClient, redirect_uri: str, state: str, verifier: str
    ) -> str: ...

    def complete(
        self, client: OAuthClient, redirect_uri: str, code: str, verifier: str
    ) -> list[ConnectedChannel]: ...

    def check_client(self, client_id: str, client_secret: str) -> None: ...


class Publisher(Protocol):
    """Uploads to one platform. The queue, its crash safety and Night Studio are shared by every platform."""

    label: str

    def access_token(self, client: OAuthClient, refresh_token: str) -> AccessToken: ...

    def chunk_length(self, start: int, size_bytes: int, preferred: int) -> int:
        """How many bytes the next request sends, from `start`."""
        ...

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str:
        """Opens an upload session and returns what resumes it, saved before any byte is sent."""
        ...

    def send_chunk(
        self, token: str, session: str, file: Path, start: int, length: int, size_bytes: int
    ) -> UploadProgress: ...

    def resume(self, token: str, session: str, size_bytes: int) -> UploadProgress: ...

    def status(self, token: str, video_id: str) -> VideoStatus: ...

    def revoke(self, client: OAuthClient, refresh_token: str) -> None: ...

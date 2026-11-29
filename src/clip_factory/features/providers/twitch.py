from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .contracts import ProviderError, ProviderObservation, ResolvedMedia
from .probe import MetadataProbe, probe_metadata
from .youtube import (
    MAXIMUM_CATEGORY_LENGTH,
    MAXIMUM_PUBLIC_TITLE_LENGTH,
    _count,
    _public_text,
    select_media,
)

TWITCH_LOGIN = re.compile(r"[a-z0-9_]{1,25}\Z")
TWITCH_BROADCAST_ID = re.compile(r"[0-9]{1,30}\Z")
HELIX_ROOT = "https://api.twitch.tv/helix/"
TOKEN_URL = "https://id.twitch.tv/oauth2/token"
HELIX_TIMEOUT_SECONDS = 10
MAXIMUM_HELIX_BYTES = 256 * 1024
TWITCH_MEDIA_DOMAINS = ("ttvnw.net", "twitch.tv")
# Public Twitch VOD playlists also use specific CloudFront distributions.
TWITCH_VOD_CDN_HOSTS = (
    "d2nvs31859zcd8.cloudfront.net",
    "d3stzm2eumvgb4.cloudfront.net",
    "dgeft87wbj63p.cloudfront.net",
    "d1m7jfoe9zdc1j.cloudfront.net",
)


@dataclass(frozen=True)
class TwitchCredentials:
    client_id: str = field(repr=False)
    app_token: str = field(repr=False)


def _started_at(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        started = datetime.fromisoformat(value)
    except ValueError:
        return None
    return started if started.tzinfo is not None else None


class TwitchCredentialSource(Protocol):
    """Supplies Helix credentials and replaces an app token Twitch has stopped accepting."""

    def current(self) -> TwitchCredentials | None: ...

    def refresh(self, rejected: TwitchCredentials) -> TwitchCredentials | None: ...


class FixedCredentials:
    def __init__(self, credentials: TwitchCredentials) -> None:
        self._credentials = credentials

    def current(self) -> TwitchCredentials | None:
        return self._credentials

    def refresh(self, rejected: TwitchCredentials) -> TwitchCredentials | None:
        return None


HelixRequest = Callable[[str, dict[str, str], TwitchCredentials], dict[str, Any]]


def request_app_token(client_id: str, client_secret: str) -> tuple[str, int]:
    """An app access token and its lifetime in seconds, from Twitch's client credentials flow."""
    body = urlencode(
        {"client_id": client_id, "client_secret": client_secret, "grant_type": "client_credentials"}
    ).encode("ascii")
    request = Request(TOKEN_URL, data=body, method="POST")
    try:
        with urlopen(request, timeout=HELIX_TIMEOUT_SECONDS) as response:
            raw = response.read(MAXIMUM_HELIX_BYTES + 1)
        result = json.loads(raw) if len(raw) <= MAXIMUM_HELIX_BYTES else None
    except HTTPError as error:
        # Twitch answers an unknown client or wrong secret with 400 or 403.
        reason = "auth_required" if error.code in {400, 401, 403} else "provider_unavailable"
        if error.code == 429:
            reason = "provider_rate_limited"
        error.close()
        raise ProviderError(reason) from None
    except (OSError, URLError):
        raise ProviderError("provider_unavailable") from None
    except (ValueError, UnicodeError):
        raise ProviderError("invalid_provider_response") from None
    token = result.get("access_token") if isinstance(result, dict) else None
    lifetime = result.get("expires_in") if isinstance(result, dict) else None
    if not isinstance(token, str) or not token or not isinstance(lifetime, int) or lifetime <= 0:
        raise ProviderError("invalid_provider_response")
    return token, lifetime


def request_helix(
    endpoint: str, query: dict[str, str], credentials: TwitchCredentials
) -> dict[str, Any]:
    request = Request(
        HELIX_ROOT + endpoint + "?" + urlencode(query),
        headers={
            "Client-Id": credentials.client_id,
            "Authorization": "Bearer " + credentials.app_token,
        },
    )
    try:
        with urlopen(request, timeout=HELIX_TIMEOUT_SECONDS) as response:
            body = response.read(MAXIMUM_HELIX_BYTES + 1)
        if len(body) > MAXIMUM_HELIX_BYTES:
            raise ProviderError("provider_response_too_large")
        result = json.loads(body)
    except HTTPError as error:
        reason = "auth_required" if error.code in {401, 403} else "provider_unavailable"
        if error.code == 429:
            reason = "provider_rate_limited"
        error.close()
        raise ProviderError(reason) from None
    except (OSError, URLError):
        raise ProviderError("provider_unavailable") from None
    except (ValueError, UnicodeError):
        raise ProviderError("invalid_provider_response") from None
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise ProviderError("invalid_provider_response")
    return result


def twitch_channel_url(channel_id: str) -> str:
    if not TWITCH_LOGIN.fullmatch(channel_id):
        raise ValueError("Twitch channel must be a lowercase login")
    return f"https://www.twitch.tv/{channel_id}"


class TwitchProvider:
    def __init__(
        self,
        credentials: TwitchCredentials | TwitchCredentialSource | None = None,
        request: HelixRequest = request_helix,
        probe: MetadataProbe = probe_metadata,
    ) -> None:
        self._credentials = (
            FixedCredentials(credentials)
            if isinstance(credentials, TwitchCredentials)
            else credentials
        )
        self._request = request
        self._probe = probe

    def _helix(self, endpoint: str, query: dict[str, str]) -> dict[str, Any]:
        credentials = self._credentials.current() if self._credentials else None
        if credentials is None:
            raise ProviderError("auth_required")
        try:
            return self._request(endpoint, query, credentials)
        except ProviderError as error:
            # App tokens expire or get revoked; one replacement and retry, never a loop.
            if error.reason != "auth_required" or self._credentials is None:
                raise
            replacement = self._credentials.refresh(credentials)
            if replacement is None:
                raise
            return self._request(endpoint, query, replacement)

    def observe(self, channel_id: str) -> ProviderObservation:
        url = twitch_channel_url(channel_id)
        try:
            users = self._helix("users", {"login": channel_id})["data"]
            if not users:
                return ProviderObservation("unknown", reason="channel_unavailable")
            user = users[0]
            if not isinstance(user, dict) or str(user.get("login", "")).casefold() != channel_id:
                return ProviderObservation("unknown", reason="channel_identity_mismatch")
            streams = self._helix("streams", {"user_login": channel_id})["data"]
            if not streams:
                return ProviderObservation("offline", reason="channel_offline")
            stream = streams[0]
            if not isinstance(stream, dict) or stream.get("user_id") != user.get("id"):
                return ProviderObservation("unknown", reason="channel_identity_mismatch")
            broadcast_id = stream.get("id")
            if not isinstance(broadcast_id, str) or not TWITCH_BROADCAST_ID.fullmatch(broadcast_id):
                return ProviderObservation("unknown", reason="broadcast_identity_missing")
            return ProviderObservation(
                "live",
                broadcast_id=broadcast_id,
                original_url=url,
                category=_public_text(stream.get("game_name"), MAXIMUM_CATEGORY_LENGTH),
                title=_public_text(stream.get("title"), MAXIMUM_PUBLIC_TITLE_LENGTH),
                viewers=_count(stream.get("viewer_count")),
                started_at=_started_at(stream.get("started_at")),
            )
        except ProviderError as error:
            return ProviderObservation("unknown", reason=error.reason)

    def resolve(self, channel_id: str, broadcast_id: str) -> ResolvedMedia:
        url = twitch_channel_url(channel_id)
        if not TWITCH_BROADCAST_ID.fullmatch(broadcast_id):
            raise ValueError("Invalid Twitch broadcast identifier")
        observation = self.observe(channel_id)
        if observation.state != "live" or observation.broadcast_id != broadcast_id:
            raise ProviderError("broadcast_changed_or_unavailable")
        result = self._probe(url)
        metadata = result.metadata
        if str(metadata.get("id")) != broadcast_id or metadata.get("is_live") is not True:
            raise ProviderError("broadcast_changed_or_ended")
        return select_media(metadata, broadcast_id, url, TWITCH_MEDIA_DOMAINS)

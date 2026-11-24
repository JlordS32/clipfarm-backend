from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .contracts import ProviderError, ProviderObservation, ResolvedMedia
from .probe import MetadataProbe, probe_metadata
from .youtube import (
    MAXIMUM_CATEGORY_LENGTH,
    MAXIMUM_PUBLIC_TITLE_LENGTH,
    _public_text,
    select_media,
)

TWITCH_LOGIN = re.compile(r"[a-z0-9_]{1,25}\Z")
TWITCH_BROADCAST_ID = re.compile(r"[0-9]{1,30}\Z")
HELIX_ROOT = "https://api.twitch.tv/helix/"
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

    @classmethod
    def from_env(cls) -> TwitchCredentials | None:
        client_id = os.getenv("CLIPFARM_TWITCH_CLIENT_ID", "")
        token = os.getenv("CLIPFARM_TWITCH_APP_TOKEN", "")
        return cls(client_id, token) if client_id and token else None


HelixRequest = Callable[[str, dict[str, str], TwitchCredentials], dict[str, Any]]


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
        credentials: TwitchCredentials | None = None,
        request: HelixRequest = request_helix,
        probe: MetadataProbe = probe_metadata,
    ) -> None:
        self._credentials = credentials
        self._request = request
        self._probe = probe

    def observe(self, channel_id: str) -> ProviderObservation:
        url = twitch_channel_url(channel_id)
        credentials = self._credentials
        if credentials is None:
            return ProviderObservation("unknown", reason="auth_required")
        try:
            users = self._request("users", {"login": channel_id}, credentials)["data"]
            if not users:
                return ProviderObservation("unknown", reason="channel_unavailable")
            user = users[0]
            if not isinstance(user, dict) or str(user.get("login", "")).casefold() != channel_id:
                return ProviderObservation("unknown", reason="channel_identity_mismatch")
            streams = self._request("streams", {"user_login": channel_id}, credentials)["data"]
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

import re
from dataclasses import replace
from urllib.parse import quote, unquote, urlsplit

from .contracts import ChannelIdentity, ProviderError
from .probe import MetadataProbe, probe_channel_metadata
from .recorded import (
    TWITCH_HOSTS,
    YOUTUBE_HOSTS,
    canonical_recording_url,
    recording_identity,
    youtube_handle,
)
from .twitch import TWITCH_LOGIN
from .youtube import CHANNEL_ID, HANDLE

AVATAR_HOSTS = frozenset({"yt3.ggpht.com", "yt3.googleusercontent.com"})
MAXIMUM_CHANNEL_URL_LENGTH = 2000
YOUTUBE_CHANNEL_PATH = re.compile(
    r"(?:/channel/(UC[A-Za-z0-9_-]{22})|/(@[\w.-]{3,30}))"
    r"(?:/(?:featured|videos|streams|live|shorts|about))?/?"
)


def channel_page_url(identity: ChannelIdentity) -> str:
    if identity.provider == "twitch":
        return f"https://www.twitch.tv/{identity.channel_id}"
    if identity.channel_id.startswith("@"):
        return f"https://www.youtube.com/{quote(identity.channel_id, safe='@')}"
    return f"https://www.youtube.com/channel/{identity.channel_id}"


def _channel_avatar(data: dict[str, object]) -> str | None:
    thumbnails = data.get("thumbnails")
    if not isinstance(thumbnails, list):
        return None
    for entry in thumbnails:
        if not isinstance(entry, dict) or entry.get("id") == "avatar_uncropped":
            continue
        preference = entry.get("preference", 0)
        width, height = entry.get("width"), entry.get("height")
        if (isinstance(preference, int) and preference < 0) or (
            width and height and width != height
        ):
            continue
        raw = entry.get("url")
        if not isinstance(raw, str) or not 0 < len(raw) <= MAXIMUM_CHANNEL_URL_LENGTH:
            continue
        try:
            parsed = urlsplit(raw)
        except ValueError:
            continue
        if parsed.scheme == "https" and parsed.netloc in AVATAR_HOSTS and parsed.path:
            return raw
    return None


def resolve_youtube_channel(
    identity: ChannelIdentity, probe: MetadataProbe = probe_channel_metadata
) -> ChannelIdentity:
    data = probe(channel_page_url(identity)).metadata
    channel_id = data.get("channel_id")
    if not isinstance(channel_id, str) or not CHANNEL_ID.fullmatch(channel_id):
        raise ProviderError("channel_identity_missing")
    if not identity.channel_id.startswith("@") and identity.channel_id != channel_id:
        raise ProviderError("channel_identity_mismatch")
    handle = youtube_handle(data) or identity.handle
    if identity.channel_id.startswith("@") and handle is None:
        handle = identity.channel_id
    name = data.get("channel")
    return ChannelIdentity(
        "youtube",
        channel_id,
        handle,
        name.strip()[:200] if isinstance(name, str) else None,
        _channel_avatar(data),
    )


def resolve_channel_link(
    value: str, probe: MetadataProbe = probe_channel_metadata
) -> ChannelIdentity:
    clean = value.strip()
    uri = urlsplit(clean)
    if uri.scheme != "https" or uri.netloc.lower() != uri.hostname:
        raise ValueError("Paste a public HTTPS YouTube or Twitch link")
    path = unquote(uri.path)
    if uri.hostname in YOUTUBE_HOSTS and (match := YOUTUBE_CHANNEL_PATH.fullmatch(path)):
        identifier = match[1] or match[2].casefold()
        return resolve_youtube_channel(ChannelIdentity("youtube", identifier), probe)
    if uri.hostname in TWITCH_HOSTS and TWITCH_LOGIN.fullmatch(login := path.strip("/").casefold()):
        return ChannelIdentity("twitch", login)
    canonical = canonical_recording_url(clean)
    data = probe(canonical).metadata
    video_id = canonical.rsplit("=" if "youtube.com" in canonical else "/", 1)[-1]
    if str(data.get("id")) not in {video_id, f"v{video_id}"}:
        raise ProviderError("recording_identity_mismatch")
    identity = recording_identity(canonical, data)
    if identity is None:
        raise ProviderError("channel_identity_missing")
    if identity.provider == "youtube":
        try:
            return resolve_youtube_channel(identity, probe)
        except ProviderError:
            pass
    name = data.get("channel") or data.get("uploader")
    return replace(identity, name=name.strip()[:200] if isinstance(name, str) else None)


def normalized_channel(
    provider: str, channel_id: str, handle: str | None = None
) -> ChannelIdentity | None:
    if provider == "youtube":
        if CHANNEL_ID.fullmatch(channel_id):
            return ChannelIdentity(
                "youtube", channel_id, handle if handle and HANDLE.fullmatch(handle) else None
            )
        if HANDLE.fullmatch(channel_id.casefold()):
            return ChannelIdentity("youtube", channel_id.casefold())
    if provider == "twitch" and TWITCH_LOGIN.fullmatch(channel_id.casefold()):
        return ChannelIdentity("twitch", channel_id.casefold())
    return None

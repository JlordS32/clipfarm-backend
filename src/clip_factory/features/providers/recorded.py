import math
import re
from dataclasses import dataclass, field
from functools import partial
from urllib.parse import parse_qs, urlsplit

from .contracts import ChannelIdentity, ResolvedMedia
from .page_image import metadata_image
from .probe import DEFAULT_SOURCE_QUALITY, MetadataProbe, probe_metadata
from .twitch import TWITCH_LOGIN, TWITCH_MEDIA_DOMAINS, TWITCH_VOD_CDN_HOSTS
from .youtube import CHANNEL_ID, HANDLE, VIDEO_ID, YOUTUBE_MEDIA_DOMAINS, select_media

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
TWITCH_HOSTS = {"twitch.tv", "www.twitch.tv"}
TWITCH_VOD_HOSTS = {*TWITCH_HOSTS, "m.twitch.tv"}
TWITCH_VOD = re.compile(r"/(?:videos|[a-zA-Z0-9_]{1,25}/v(?:ideo)?)/([0-9]{1,30})/?")
YOUTUBE_PATH = re.compile(r"/(?:shorts|live)/([A-Za-z0-9_-]{11})")


def canonical_recording_url(value: str) -> str:
    parsed = urlsplit(value.strip())
    host = parsed.hostname
    if parsed.scheme != "https" or parsed.netloc.lower() != host:
        raise ValueError("Use a public HTTPS YouTube video or Twitch VOD link")
    video_id = ""
    if host in YOUTUBE_HOSTS:
        if parsed.path == "/watch":
            values = parse_qs(parsed.query).get("v", [])
            video_id = values[0] if len(values) == 1 else ""
        elif match := YOUTUBE_PATH.fullmatch(parsed.path):
            video_id = match[1]
    elif host == "youtu.be":
        video_id = parsed.path.removeprefix("/")
    elif host in TWITCH_VOD_HOSTS and (match := TWITCH_VOD.fullmatch(parsed.path)):
        return f"https://www.twitch.tv/videos/{match[1]}"
    if VIDEO_ID.fullmatch(video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    raise ValueError("Use a public YouTube video or Twitch VOD link")


@dataclass(frozen=True)
class RecordedMedia:
    media: ResolvedMedia
    creator: str
    duration_ms: int
    provider: str | None = None
    channel_id: str | None = None
    channel_handle: str | None = None
    # YouTube's "Most replayed" graph as the provider sent it; detection validates it before use.
    heatmap: object = field(default=None, repr=False, compare=False)
    # The recording was a live broadcast, so a chat replay may exist.
    was_live: bool = False
    # Provider still, when it is on an allowed public CDN.
    thumbnail: str | None = None
    # The video's or stream's own title, one line, as the provider gave it.
    title: str | None = None

    @property
    def channel_identity(self) -> ChannelIdentity | None:
        if self.channel_id is None:
            return None
        if self.provider == "youtube":
            return ChannelIdentity("youtube", self.channel_id, self.channel_handle)
        if self.provider == "twitch":
            return ChannelIdentity("twitch", self.channel_id)
        return None


def youtube_handle(data: dict[str, object]) -> str | None:
    for key in ("uploader_id", "channel", "uploader"):
        value = data.get(key)
        if isinstance(value, str) and HANDLE.fullmatch(value.casefold()):
            return value.casefold()
    return None


def recording_identity(canonical: str, data: dict[str, object]) -> ChannelIdentity | None:
    if canonical.startswith("https://www.youtube.com/"):
        channel = data.get("channel_id")
        handle = youtube_handle(data)
        if isinstance(channel, str) and CHANNEL_ID.fullmatch(channel):
            return ChannelIdentity("youtube", channel, handle)
        return ChannelIdentity("youtube", handle) if handle else None
    for key in ("uploader_id", "channel"):
        login = data.get(key)
        if isinstance(login, str) and TWITCH_LOGIN.fullmatch(login.casefold()):
            return ChannelIdentity("twitch", login.casefold())
    return None


def recording_channel(canonical: str, data: dict[str, object]) -> tuple[str, str | None]:
    identity = recording_identity(canonical, data)
    provider = "youtube" if canonical.startswith("https://www.youtube.com/") else "twitch"
    return provider, identity.channel_id if identity else None


def stream_title(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    # The owner's own recording names stop at 120 characters; a stream title is held to the same.
    longest = 120
    line = " ".join(value.split())
    return line[:longest] or None


def resolve_recording(
    url: str, probe: MetadataProbe | None = None, *, max_height: int = DEFAULT_SOURCE_QUALITY
) -> RecordedMedia:
    canonical = canonical_recording_url(url)
    probe = probe or partial(probe_metadata, max_height=max_height)
    youtube = canonical.startswith("https://www.youtube.com/")
    video_id = canonical.rsplit("=" if youtube else "/", 1)[-1]
    data = probe(canonical).metadata
    expected_ids = {video_id} if youtube else {video_id, f"v{video_id}"}
    if str(data.get("id")) not in expected_ids:
        raise ValueError("Recording identity could not be verified")
    if data.get("is_live") or data.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        raise ValueError("The recording must be available for playback")
    duration = data.get("duration")
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("Recording duration is unavailable")
    creator = next(
        (
            value.strip()[:200]
            for key in ("uploader", "channel")
            if isinstance(value := data.get(key), str) and value.strip()
        ),
        "YouTube" if youtube else "Twitch",
    )
    domains = YOUTUBE_MEDIA_DOMAINS if youtube else TWITCH_MEDIA_DOMAINS
    identity = recording_identity(canonical, data)
    return RecordedMedia(
        select_media(
            data, video_id, canonical, domains, exact_hosts=() if youtube else TWITCH_VOD_CDN_HOSTS
        ),
        creator,
        round(duration * 1000),
        identity.provider if identity else ("youtube" if youtube else "twitch"),
        identity.channel_id if identity else None,
        identity.handle if identity else None,
        heatmap=data.get("heatmap"),
        was_live=bool(data.get("was_live")) or data.get("live_status") == "was_live",
        thumbnail=metadata_image(data),
        title=stream_title(data.get("title")),
    )

import math
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from .contracts import ResolvedMedia
from .probe import MetadataProbe, probe_metadata
from .twitch import TWITCH_MEDIA_DOMAINS
from .youtube import VIDEO_ID, YOUTUBE_MEDIA_DOMAINS, select_media

YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
TWITCH_HOSTS = {"twitch.tv", "www.twitch.tv"}
TWITCH_VOD = re.compile(r"/videos/([0-9]{1,30})")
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
    elif host in TWITCH_HOSTS and (match := TWITCH_VOD.fullmatch(parsed.path)):
        return f"https://www.twitch.tv/videos/{match[1]}"
    if VIDEO_ID.fullmatch(video_id):
        return f"https://www.youtube.com/watch?v={video_id}"
    raise ValueError("Use a public YouTube video or Twitch VOD link")


@dataclass(frozen=True)
class RecordedMedia:
    media: ResolvedMedia
    creator: str
    duration_ms: int


def resolve_recording(url: str, probe: MetadataProbe = probe_metadata) -> RecordedMedia:
    canonical = canonical_recording_url(url)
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
    return RecordedMedia(
        select_media(data, video_id, canonical, domains), creator, round(duration * 1000)
    )

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from .contracts import ProviderError, ProviderObservation, ResolvedMedia
from .probe import MetadataProbe, probe_metadata

CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")
HANDLE = re.compile(r"@[\w.-]{3,30}\Z")
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}\Z")
YOUTUBE_MEDIA_DOMAINS = ("googlevideo.com", "youtube.com")
OFFLINE_STATUSES = frozenset({"not_live", "is_upcoming", "was_live", "post_live"})
MAXIMUM_PUBLIC_TITLE_LENGTH = 300
MAXIMUM_CATEGORY_LENGTH = 120


def youtube_channel_url(channel_id: str) -> str:
    if CHANNEL_ID.fullmatch(channel_id):
        return f"https://www.youtube.com/channel/{channel_id}/live"
    if HANDLE.fullmatch(channel_id):
        return f"https://www.youtube.com/{channel_id}/live"
    raise ValueError("YouTube channel must be a canonical UC identifier or @handle")


def _public_text(value: Any, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    return "".join(character for character in value if ord(character) >= 32)[:maximum] or None


def _count(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _playback_url(value: Any, domains: tuple[str, ...], exact_hosts: tuple[str, ...]) -> str:
    if not isinstance(value, str):
        raise ProviderError("playback_unavailable")
    try:
        host = urlsplit(value).hostname or ""
    except ValueError:
        raise ProviderError("invalid_playback_host") from None
    if host not in exact_hosts and not any(
        host == domain or host.endswith("." + domain) for domain in domains
    ):
        raise ProviderError("invalid_playback_host")
    return value


def select_media(
    metadata: dict[str, Any],
    broadcast_id: str,
    original_url: str,
    domains: tuple[str, ...],
    *,
    exact_hosts: tuple[str, ...] = (),
) -> ResolvedMedia:
    requested = metadata.get("requested_formats")
    if isinstance(requested, list) and requested:
        formats = [entry for entry in requested if isinstance(entry, dict)]
        video = next(
            (entry for entry in formats if entry.get("vcodec") not in {None, "none"}), None
        )
        audio = next((entry for entry in formats if _has_audio(entry)), None)
        if video is None or audio is None:
            raise ProviderError("audio_video_required")
        return ResolvedMedia(
            broadcast_id,
            original_url,
            _playback_url(video.get("url"), domains, exact_hosts),
            _playback_url(audio.get("url"), domains, exact_hosts) if audio is not video else None,
        )
    if metadata.get("vcodec") in {None, "none"} or not _has_audio(metadata):
        raise ProviderError("audio_video_required")
    return ResolvedMedia(
        broadcast_id, original_url, _playback_url(metadata.get("url"), domains, exact_hosts)
    )


def _has_audio(metadata: dict[str, Any]) -> bool:
    # Live HLS audio-only selections can omit a codec while retaining audio_ext.
    return metadata.get("acodec") not in {None, "none"} or metadata.get("audio_ext") not in {
        None,
        "none",
    }


class YouTubeProvider:
    def __init__(self, probe: MetadataProbe = probe_metadata) -> None:
        self._probe = probe

    def observe(self, channel_id: str) -> ProviderObservation:
        url = youtube_channel_url(channel_id)
        try:
            result = self._probe(url)
        except ProviderError as error:
            return ProviderObservation("unknown", reason=error.reason)
        if result.reason == "channel_offline":
            return ProviderObservation("offline", reason="channel_offline")
        metadata = result.metadata
        status = metadata.get("live_status")
        if status in OFFLINE_STATUSES:
            return ProviderObservation("offline", reason=str(status))
        if status != "is_live":
            return ProviderObservation("unknown", reason="live_status_missing")
        broadcast_id = metadata.get("id")
        if not isinstance(broadcast_id, str) or not VIDEO_ID.fullmatch(broadcast_id):
            return ProviderObservation("unknown", reason="broadcast_identity_missing")
        actual_channel = metadata.get("channel_id")
        if CHANNEL_ID.fullmatch(channel_id) and actual_channel != channel_id:
            return ProviderObservation("unknown", reason="channel_identity_mismatch")
        categories = metadata.get("categories")
        category = (
            _public_text(categories[0], MAXIMUM_CATEGORY_LENGTH)
            if isinstance(categories, list) and categories
            else None
        )
        return ProviderObservation(
            "live",
            broadcast_id=broadcast_id,
            original_url=f"https://www.youtube.com/watch?v={broadcast_id}",
            category=category,
            title=_public_text(metadata.get("title"), MAXIMUM_PUBLIC_TITLE_LENGTH),
            viewers=_count(metadata.get("concurrent_view_count")),
            started_at=(
                datetime.fromtimestamp(started, UTC)
                if (started := _count(metadata.get("release_timestamp"))) is not None
                else None
            ),
        )

    def resolve(self, channel_id: str, broadcast_id: str) -> ResolvedMedia:
        youtube_channel_url(channel_id)
        if not VIDEO_ID.fullmatch(broadcast_id):
            raise ValueError("Invalid YouTube broadcast identifier")
        url = f"https://www.youtube.com/watch?v={broadcast_id}"
        result = self._probe(url)
        metadata = result.metadata
        if metadata.get("id") != broadcast_id or metadata.get("live_status") != "is_live":
            raise ProviderError("broadcast_changed_or_ended")
        if CHANNEL_ID.fullmatch(channel_id) and metadata.get("channel_id") != channel_id:
            raise ProviderError("channel_identity_mismatch")
        return select_media(metadata, broadcast_id, url, YOUTUBE_MEDIA_DOMAINS)

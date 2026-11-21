import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from clip_factory.features.processing import inspect_media
from clip_factory.features.providers import resolve_recording
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .sources import SourceCredit
from .video_link import VideoLinkImport

DOWNLOAD_TIMEOUT_SECONDS = 180
READ_TIMEOUT_US = 10_000_000
DURATION_TOLERANCE_MS = 250
CONTAINER_PADDING_MS = 100
GOOGLEVIDEO_REQUEST_BYTES = 512 * 1024


def transfer_window(
    video: str,
    audio: str | None,
    start_ms: int,
    duration_ms: int,
    destination: Path,
    byte_limit: int,
    *,
    protocols: str = "https,tls,tcp,crypto",
) -> None:
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    for url in (video, audio):
        if url is not None:
            if url.startswith("https://"):
                command += ["-tls_verify", "1"]
                host = urlsplit(url).hostname or ""
                if host == "googlevideo.com" or host.endswith(".googlevideo.com"):
                    # Short range requests keep the initial probe and subsequent seeks bounded.
                    chunk = str(GOOGLEVIDEO_REQUEST_BYTES)
                    command += [
                        "-request_size",
                        chunk,
                        "-initial_request_size",
                        chunk,
                        "-multiple_requests",
                        "1",
                    ]
            command += [
                "-protocol_whitelist",
                protocols,
                "-rw_timeout",
                str(READ_TIMEOUT_US),
                "-ss",
                f"{start_ms / 1000:.3f}",
                "-i",
                url,
            ]
    command += [
        "-map",
        "0:v:0",
        "-map",
        "1:a:0" if audio else "0:a:0",
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-t",
        f"{duration_ms / 1000:.3f}",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-fs",
        str(byte_limit),
        str(destination),
    ]
    try:
        subprocess.run(
            command,
            check=True,
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("Could not retrieve the requested recording window") from None


def fetch_video_window(
    request: VideoLinkImport, destination: Path, byte_limit: int
) -> SourceCredit:
    recording = resolve_recording(request.url)
    end_ms = request.end_ms
    if end_ms is None:
        end_ms = min(recording.duration_ms, request.start_ms + SOURCE_WINDOW_MAX_MS)
    if not request.start_ms < end_ms <= recording.duration_ms:
        raise ValueError("Requested window is outside the recording")
    duration_ms = end_ms - request.start_ms
    transfer_window(
        recording.media.video_url,
        recording.media.audio_url,
        request.start_ms,
        min(duration_ms, SOURCE_WINDOW_MAX_MS - CONTAINER_PADDING_MS),
        destination,
        byte_limit,
    )
    if destination.stat().st_size > byte_limit:
        raise ValueError("Recording window exceeds the byte limit")
    media = inspect_media(destination)
    if (
        not media.has_audio
        or media.duration_ms > SOURCE_WINDOW_MAX_MS
        or abs(media.duration_ms - duration_ms) > DURATION_TOLERANCE_MS
    ):
        raise ValueError("Retrieved media does not match the requested window")
    return SourceCredit(recording.creator, request.url, request.start_ms)

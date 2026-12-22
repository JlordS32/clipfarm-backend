import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from clip_factory.features.processing import inspect_media
from clip_factory.features.providers import DEFAULT_SOURCE_QUALITY, resolve_recording
from clip_factory.infrastructure.cpu import media_threads
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .sources import SourceCredit
from .video_link import VideoLinkImport

DOWNLOAD_TIMEOUT_SECONDS = 180
READ_TIMEOUT_US = 10_000_000
DURATION_TOLERANCE_MS = 250
CONTAINER_PADDING_MS = 100
GOOGLEVIDEO_REQUEST_BYTES = 512 * 1024


DEFAULT_PROTOCOLS = "https,tls,tcp,crypto"
SCAN_SAMPLE_RATE = 16000


def _is_googlevideo(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host == "googlevideo.com" or host.endswith(".googlevideo.com")


# FFmpeg starts an audio-only HLS input at the segment before the requested time instead of at that time, so the
# source's own timestamps are kept and trimmed here. Twitch is left out: its timestamps can restart mid-recording.
KEEP_SOURCE_TIMESTAMPS = ["-copyts", "-start_at_zero"]


def _trim_start(prefix: str, start_ms: int) -> str:
    start = f"{start_ms / 1000:.3f}"
    return f"{prefix}trim=start={start},{prefix}setpts=PTS-{start}/TB"


def _seek_input(url: str, start_ms: int, protocols: str) -> list[str]:
    arguments: list[str] = []
    if url.startswith("https://"):
        arguments += ["-tls_verify", "1"]
        if _is_googlevideo(url):
            # Short range requests keep the initial probe and subsequent seeks bounded.
            chunk = str(GOOGLEVIDEO_REQUEST_BYTES)
            arguments += [
                "-request_size",
                chunk,
                "-initial_request_size",
                chunk,
                "-multiple_requests",
                "1",
            ]
    return arguments + [
        "-protocol_whitelist",
        protocols,
        "-rw_timeout",
        str(READ_TIMEOUT_US),
        "-ss",
        f"{start_ms / 1000:.3f}",
        "-i",
        url,
    ]


def _run_transfer(command: list[str]) -> None:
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


def transfer_audio(
    url: str,
    start_ms: int,
    duration_ms: int,
    destination: Path,
    byte_limit: int,
    *,
    protocols: str = DEFAULT_PROTOCOLS,
) -> None:
    # Mono audio only, so a recording scan never holds the recording's video.
    exact = _is_googlevideo(url)
    _run_transfer(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
        + (KEEP_SOURCE_TIMESTAMPS if exact else [])
        + _seek_input(url, start_ms, protocols)
        + (["-af", _trim_start("a", start_ms)] if exact else [])
        + [
            "-map",
            "0:a:0",
            "-vn",
            "-map_metadata",
            "-1",
            "-t",
            f"{duration_ms / 1000:.3f}",
            "-ac",
            "1",
            "-ar",
            str(SCAN_SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            "-fs",
            str(byte_limit),
            str(destination),
        ]
    )


def transfer_window(
    video: str,
    audio: str | None,
    start_ms: int,
    duration_ms: int,
    destination: Path,
    byte_limit: int,
    *,
    protocols: str = DEFAULT_PROTOCOLS,
) -> None:
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    exact = audio is not None and _is_googlevideo(audio)
    if exact:
        command += KEEP_SOURCE_TIMESTAMPS
    for url in (video, audio):
        if url is not None:
            command += _seek_input(url, start_ms, protocols)
    if exact:
        command += ["-vf", _trim_start("", start_ms), "-af", _trim_start("a", start_ms)]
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
        # The render encodes again, so the window it reads is kept near-lossless.
        "-crf",
        "18",
        "-threads",
        str(media_threads()),
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-fs",
        str(byte_limit),
        str(destination),
    ]
    _run_transfer(command)


def fetch_video_window(
    request: VideoLinkImport, destination: Path, byte_limit: int
) -> SourceCredit:
    max_height = request.max_height or DEFAULT_SOURCE_QUALITY
    recording = resolve_recording(request.url, max_height=max_height)
    # The byte limit is set for 1080p; a taller picture is allowed the same bytes per pixel.
    byte_limit = byte_limit * max(1, max_height * max_height) // (DEFAULT_SOURCE_QUALITY**2)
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
    return SourceCredit(
        recording.creator, request.url, request.start_ms, recording.channel_identity
    )

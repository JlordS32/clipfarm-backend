import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Event, Thread
from typing import Any, Literal

from .contracts import ProviderError

PROBE_TIMEOUT_SECONDS = 45
PROBE_SOCKET_TIMEOUT_SECONDS = 10
MAXIMUM_METADATA_BYTES = 8 * 1024 * 1024
MAXIMUM_ERROR_BYTES = 64 * 1024
READ_CHUNK_BYTES = 16 * 1024
PROBE_TERMINATION_SECONDS = 5
# The tallest picture a recording is fetched at. Clips are 1080x1920, so a taller source keeps a 9:16 crop of
# 16:9 gameplay sharp (1080p gives it 608 px of width to stretch, 1440p 810, 4K 1215) at the cost of size.
SourceQuality = Literal[720, 1080, 1440, 2160]
DEFAULT_SOURCE_QUALITY: SourceQuality = 1080


def media_format(max_height: int = DEFAULT_SOURCE_QUALITY) -> str:
    # HDR streams are passed over when an SDR one exists; `=?` also keeps formats that do not say (Twitch).
    # HLS comes first because YouTube can answer 403 on its direct media links partway through a recording.
    cap = f"[height<={max_height}]"
    hls = "[protocol*=m3u8]"
    return (
        f"bestvideo{cap}{hls}[dynamic_range=?SDR]+bestaudio{hls}/best{cap}{hls}[dynamic_range=?SDR]"
        f"/bestvideo{cap}[dynamic_range=?SDR]+bestaudio/best{cap}[dynamic_range=?SDR]"
        f"/bestvideo{cap}+bestaudio/best{cap}/best"
    )


@dataclass(frozen=True)
class ProbeResult:
    metadata: dict[str, Any] = field(default_factory=dict, repr=False)
    reason: str = "observed"


MetadataProbe = Callable[[str], ProbeResult]


def probe_metadata(url: str, max_height: int = DEFAULT_SOURCE_QUALITY) -> ProbeResult:
    return _probe(url, ["--no-playlist", "--format", media_format(max_height)])


def probe_channel_metadata(url: str) -> ProbeResult:
    return _probe(url, ["--flat-playlist", "--ignore-no-formats-error"], allow_playlist=True)


def _probe(url: str, options: list[str], *, allow_playlist: bool = False) -> ProbeResult:
    command = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-js-runtimes",
        "--no-remote-components",
        "--no-cookies-from-browser",
        "--no-cache-dir",
        "--playlist-end",
        "1",
        "--no-live-from-start",
        "--skip-download",
        "--dump-single-json",
        "--no-warnings",
        "--socket-timeout",
        str(PROBE_SOCKET_TIMEOUT_SECONDS),
        "--retries",
        "0",
        "--extractor-retries",
        "0",
        *options,
        "--",
        url,
    ]
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
    except OSError:
        raise ProviderError("resolver_unavailable") from None
    output = bytearray()
    errors = bytearray()
    oversized = Event()

    def read_stream(stream: Any, target: bytearray, maximum: int) -> None:
        try:
            while chunk := stream.read(READ_CHUNK_BYTES):
                if len(target) + len(chunk) > maximum:
                    oversized.set()
                    if process.poll() is None:
                        process.kill()
                    return
                target.extend(chunk)
        finally:
            stream.close()

    readers = [
        Thread(target=read_stream, args=(process.stdout, output, MAXIMUM_METADATA_BYTES)),
        Thread(target=read_stream, args=(process.stderr, errors, MAXIMUM_ERROR_BYTES)),
    ]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=PROBE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=PROBE_TERMINATION_SECONDS)
        raise ProviderError("provider_timeout") from None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=PROBE_TERMINATION_SECONDS)
        for reader in readers:
            reader.join(timeout=PROBE_TERMINATION_SECONDS)
    if oversized.is_set():
        raise ProviderError("provider_response_too_large")
    if process.returncode:
        diagnostic = errors.decode("utf-8", errors="replace").casefold()
        if "channel is not currently live" in diagnostic:
            return ProbeResult(reason="channel_offline")
        raise ProviderError("provider_unavailable")
    try:
        metadata = json.loads(output)
    except (ValueError, UnicodeError):
        raise ProviderError("invalid_provider_response") from None
    if not isinstance(metadata, dict) or (
        not allow_playlist and metadata.get("_type") in {"playlist", "multi_video"}
    ):
        raise ProviderError("invalid_provider_response")
    return ProbeResult(metadata)

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

PROBE_TIMEOUT_SECONDS = 30
MILLISECONDS_PER_SECOND = 1000
HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67"})


@dataclass(frozen=True)
class MediaInfo:
    duration_ms: int
    width: int
    height: int
    has_audio: bool
    hdr: bool = False


def inspect_media(source: Path, executable: str = "ffprobe") -> MediaInfo:
    result = subprocess.run(
        [executable, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(source)],
        capture_output=True,
        text=True,
        check=True,
        timeout=PROBE_TIMEOUT_SECONDS,
    )
    info = json.loads(result.stdout)
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    if video is None:
        raise ValueError("Source has no video stream")
    duration_ms = round(float(info["format"]["duration"]) * MILLISECONDS_PER_SECOND)
    if duration_ms <= 0:
        raise ValueError("Source duration must be positive")
    return MediaInfo(
        duration_ms=duration_ms,
        width=int(video["width"]),
        height=int(video["height"]),
        has_audio=any(s["codec_type"] == "audio" for s in info["streams"]),
        hdr=video.get("color_transfer") in HDR_TRANSFERS,
    )

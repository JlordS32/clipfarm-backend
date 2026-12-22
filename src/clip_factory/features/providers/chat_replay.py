import logging
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from clip_factory.infrastructure.logging import log_event

from .contracts import ProviderError

logger = logging.getLogger(__name__)
REPLAY_SOCKET_TIMEOUT_SECONDS = 15
REPLAY_POLL_SECONDS = 1.0
REPLAY_TERMINATION_SECONDS = 5
# How often the download reports how far into the recording it has reached, and how much of the file's end it
# reads to find that.
REPLAY_PROGRESS_SECONDS = 5.0
REPLAY_TAIL_BYTES = 64 * 1024
REPLAY_OFFSET = re.compile(rb'"videoOffsetTimeMsec":\s*"(\d+)"')
ReplayProgress = Callable[[int], None]


@dataclass(frozen=True)
class ChatReplay:
    path: Path
    # False when the download stopped at its time or size limit; the file then covers the recording's start only.
    complete: bool


class ChatReplayFetcher(Protocol):
    def __call__(
        self,
        url: str,
        destination: Path,
        byte_limit: int,
        timeout_seconds: int,
        progress: ReplayProgress | None = None,
    ) -> ChatReplay: ...


def _replay_files(destination: Path) -> list[Path]:
    # yt-dlp deletes each fragment file once it is merged, so one can vanish between listing and reading it.
    return sorted(
        path for path in destination.glob("chat*.live_chat.json*") if "-Frag" not in path.name
    )


def replay_offset_ms(destination: Path) -> int | None:
    """The latest video offset in the replay written so far, read from the end of the file."""
    files = _replay_files(destination)
    if not files:
        return None
    try:
        with files[0].open("rb") as replay:
            replay.seek(max(0, files[0].stat().st_size - REPLAY_TAIL_BYTES))
            offsets = REPLAY_OFFSET.findall(replay.read())
    except OSError:
        return None
    return int(offsets[-1]) if offsets else None


def fetch_chat_replay(
    url: str,
    destination: Path,
    byte_limit: int,
    timeout_seconds: int,
    progress: ReplayProgress | None = None,
) -> ChatReplay:
    """Downloads a saved YouTube stream's public chat replay through yt-dlp, without signing in. The download stops
    at `timeout_seconds` or `byte_limit`; whatever arrived is still returned as a partial replay."""
    destination.mkdir(parents=True, exist_ok=True)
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
        "--no-playlist",
        "--skip-download",
        "--write-subs",
        "--sub-langs",
        "live_chat",
        "--no-warnings",
        "--quiet",
        "--socket-timeout",
        str(REPLAY_SOCKET_TIMEOUT_SECONDS),
        "--output",
        str(destination / "chat.%(ext)s"),
        "--",
        url,
    ]
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as error:
        log_event(logger, logging.WARNING, "provider.replay.failed", reason=error)
        raise ProviderError("resolver_unavailable") from None

    # Poll instead of waiting so an oversized or slow replay is cut off at its limit.
    deadline = time.monotonic() + timeout_seconds
    next_report = time.monotonic() + REPLAY_PROGRESS_SECONDS
    complete = False
    try:
        while True:
            if progress is not None and time.monotonic() >= next_report:
                next_report = time.monotonic() + REPLAY_PROGRESS_SECONDS
                if (offset := replay_offset_ms(destination)) is not None:
                    progress(offset)
            if process.poll() is not None:
                complete = process.returncode == 0
                break
            if time.monotonic() >= deadline or (
                sum(path.stat().st_size for path in _replay_files(destination)) > byte_limit
            ):
                break
            time.sleep(REPLAY_POLL_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=REPLAY_TERMINATION_SECONDS)

    files = _replay_files(destination)
    if not files:
        raise ProviderError("chat_replay_unavailable")
    return ChatReplay(files[0], complete)

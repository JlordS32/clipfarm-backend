"""Live chat transports, read without signing in. Viewer text is untrusted: transports only pass it on to be counted,
never acted on."""

import json
import random
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from typing import Any, Protocol

from .contracts import ProviderError

# Receive time, author identity and message text.
ChatEmit = Callable[[datetime, str, str], None]
MAXIMUM_LINE_BYTES = 64 * 1024
MAXIMUM_TEXT_LENGTH = 500
# One yt-dlp chat line holds a whole batch of actions, so it may be far longer than one IRC line.
MAXIMUM_YOUTUBE_LINE_BYTES = 1024 * 1024
TWITCH_LOGIN = re.compile(r"[a-z0-9_]{1,25}")
YOUTUBE_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class ChatTransport(Protocol):
    source: str

    def run(self, emit: ChatEmit, stop: Event) -> None:
        """Reads until `stop` is set; raises ProviderError with a public reason when the chat ends or fails."""
        ...


class TwitchChatTransport:
    """Twitch chat over IRC as an anonymous read-only `justinfan` user."""

    source = "twitch_irc"
    address = ("irc.chat.twitch.tv", 6667)
    # Twitch pings about every five minutes, so a longer silence means the connection is gone.
    stalled_seconds = 360
    receive_timeout_seconds = 1.0
    connect_timeout_seconds = 10.0
    # Twitch treats any `justinfan` nick with a number as an anonymous reader.
    anonymous_suffix = (10000, 99999)
    privmsg = re.compile(r"^:([a-z0-9_]{1,25})![^ ]+ PRIVMSG #[a-z0-9_]+ :(.*)$")

    def __init__(
        self,
        login: str,
        connect: Callable[..., socket.socket] = socket.create_connection,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        if TWITCH_LOGIN.fullmatch(login) is None:
            raise ValueError("Twitch chat needs a channel login")
        self.login = login
        self.connect = connect
        self.clock = clock

    def run(self, emit: ChatEmit, stop: Event) -> None:
        try:
            connection = self.connect(self.address, timeout=self.connect_timeout_seconds)
        except OSError:
            raise ProviderError("chat_unreachable") from None
        try:
            connection.settimeout(self.receive_timeout_seconds)
            nick = f"justinfan{random.randint(*self.anonymous_suffix)}"
            connection.sendall(f"NICK {nick}\r\nJOIN #{self.login}\r\n".encode())
            buffer = b""
            heard = time.monotonic()
            while not stop.is_set():
                try:
                    data = connection.recv(4096)
                except TimeoutError:
                    if time.monotonic() - heard > self.stalled_seconds:
                        raise ProviderError("chat_stalled") from None
                    continue
                if not data:
                    raise ProviderError("chat_closed")
                heard = time.monotonic()
                buffer += data
                if len(buffer) > MAXIMUM_LINE_BYTES:
                    buffer = b""
                *lines, buffer = buffer.split(b"\r\n")
                for raw in lines:
                    line = raw.decode("utf-8", errors="replace")
                    if line.startswith("PING "):
                        connection.sendall(f"PONG {line[5:]}\r\n".encode())
                    elif match := self.privmsg.match(line):
                        emit(self.clock(), match[1], match[2][:MAXIMUM_TEXT_LENGTH])
        except OSError:
            raise ProviderError("chat_closed") from None
        finally:
            connection.close()


def _youtube_text(renderer: dict[str, Any]) -> str:
    runs = renderer.get("message")
    parts = []
    for run in runs.get("runs", []) if isinstance(runs, dict) else []:
        if isinstance(run, dict) and isinstance(run.get("text"), str):
            parts.append(run["text"])
        elif isinstance(run, dict) and isinstance(run.get("emoji"), dict):
            shortcuts = run["emoji"].get("shortcuts") or [""]
            parts.append(str(shortcuts[0]))
    return "".join(parts).strip()[:MAXIMUM_TEXT_LENGTH]


def youtube_live_messages(line: str) -> list[tuple[datetime, str, str]]:
    """Text messages in one line of yt-dlp's live chat file, timed by YouTube's own send time. Malformed lines
    are skipped."""
    try:
        actions = json.loads(line)["replayChatItemAction"]["actions"]
    except (ValueError, KeyError, TypeError):
        return []
    messages = []
    for action in actions if isinstance(actions, list) else []:
        item = (
            (action.get("addChatItemAction") or {}).get("item")
            if isinstance(action, dict)
            else None
        )
        renderer = item.get("liveChatTextMessageRenderer") if isinstance(item, dict) else None
        if not isinstance(renderer, dict):
            continue
        author, stamp = renderer.get("authorExternalChannelId"), renderer.get("timestampUsec")
        text = _youtube_text(renderer)
        if isinstance(author, str) and isinstance(stamp, str) and stamp.isdigit() and text:
            messages.append((datetime.fromtimestamp(int(stamp) / 1_000_000, UTC), author, text))
    return messages


class YouTubeChatTransport:
    """YouTube live chat followed by yt-dlp, which appends each batch to a file this tails."""

    source = "youtube_live_chat"
    poll_seconds = 1.0
    termination_seconds = 5

    def __init__(
        self,
        video_id: str,
        work_dir: Path,
        popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        if YOUTUBE_VIDEO_ID.fullmatch(video_id) is None:
            raise ValueError("YouTube chat needs a video ID")
        self.video_id = video_id
        self.work_dir = work_dir
        self.popen = popen

    def command(self) -> list[str]:
        return [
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
            "--output",
            str(self.work_dir / "chat.%(ext)s"),
            "--",
            f"https://www.youtube.com/watch?v={self.video_id}",
        ]

    def run(self, emit: ChatEmit, stop: Event) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        try:
            process = self.popen(
                self.command(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            raise ProviderError("resolver_unavailable") from None
        # yt-dlp appends to the `.part` file while the stream is live and renames it once chat ends.
        growing = self.work_dir / "chat.live_chat.json.part"
        offset = 0
        try:
            while not stop.is_set():
                ended = process.poll() is not None
                offset = self._tail(growing, offset, emit)
                if ended:
                    raise ProviderError("chat_ended")
                stop.wait(self.poll_seconds)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=self.termination_seconds)

    @staticmethod
    def _tail(path: Path, offset: int, emit: ChatEmit) -> int:
        try:
            with path.open("rb") as chat:
                chat.seek(offset)
                data = chat.read()
        except OSError:
            return offset
        # Only whole lines are read; a line yt-dlp is still writing waits for the next poll.
        complete = data.rfind(b"\n") + 1
        for raw in data[:complete].splitlines():
            if len(raw) <= MAXIMUM_YOUTUBE_LINE_BYTES:
                for message in youtube_live_messages(raw.decode("utf-8", errors="replace")):
                    emit(*message)
        return offset + complete

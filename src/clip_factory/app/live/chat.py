"""Reads a recording session's live chat beside its capture and saves distinct chatters per second. Chat is read
without signing in; when it cannot be read the session says so, and moment finding goes on with audio alone."""

import logging
import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock, Thread

from psycopg import Error as DatabaseError

from clip_factory.features.detection import ChatterWindow, LiveChatMessage, LiveChatRepository
from clip_factory.features.providers import (
    ChatTransport,
    ProviderError,
    TwitchChatTransport,
    YouTubeChatTransport,
)
from clip_factory.features.streamers import WatchConfig
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
FLUSH_SECONDS = 2.0
RECONNECT_INITIAL_SECONDS = 5
RECONNECT_MAXIMUM_SECONDS = 60
# A connection that lasted this long was healthy, so the next failure starts the backoff again.
HEALTHY_SECONDS = 60
# Moment finding only looks back a few minutes; older activity is dropped.
ACTIVITY_RETENTION = timedelta(minutes=30)
READER_JOIN_SECONDS = 10
# A second is closed once messages for it can no longer arrive: Twitch delivers as sent, while yt-dlp fetches
# YouTube chat in batches that arrived 16 s after sending at the median and 22 s at most (measured 30 Nov 2026).
TWITCH_SETTLE = timedelta(seconds=2)
SETTLE = {"twitch_irc": TWITCH_SETTLE, "youtube_live_chat": timedelta(seconds=25)}
Clock = Callable[[], datetime]


def chat_transport(config: WatchConfig, broadcast_id: str, work_dir: Path) -> ChatTransport:
    if config.provider == "twitch":
        return TwitchChatTransport(config.channel_id)
    return YouTubeChatTransport(broadcast_id, work_dir)


class ChatIngest:
    def __init__(
        self,
        repository: LiveChatRepository,
        session_id: str,
        transport: Callable[[], ChatTransport],
        work_dir: Path | None = None,
        clock: Clock = lambda: datetime.now(UTC),
    ) -> None:
        self.repository = repository
        self.session_id = session_id
        self.transport = transport
        self.work_dir = work_dir
        self.clock = clock
        # Late messages over the whole session, across reconnects.
        self.late = 0

    def run(self, stop: Event) -> None:
        backoff = RECONNECT_INITIAL_SECONDS
        try:
            while not stop.is_set():
                started = self.clock()
                # A previous connection's files would be read again or stop yt-dlp from starting.
                if self.work_dir is not None:
                    shutil.rmtree(self.work_dir, ignore_errors=True)
                try:
                    reason = self._read(stop)
                except DatabaseError:
                    reason = "chat_storage_unavailable"
                if stop.is_set():
                    break
                self._set_unavailable(reason)
                if reason == "chat_unsupported":
                    return
                log_event(
                    logger,
                    logging.INFO,
                    "live.chat.unavailable",
                    session=self.session_id,
                    reason=reason,
                )
                if (self.clock() - started).total_seconds() >= HEALTHY_SECONDS:
                    backoff = RECONNECT_INITIAL_SECONDS
                stop.wait(backoff)
                backoff = min(RECONNECT_MAXIMUM_SECONDS, backoff * 2)
        finally:
            self._set_unavailable("chat_stopped")
            if self.work_dir is not None:
                shutil.rmtree(self.work_dir, ignore_errors=True)

    def _set_unavailable(self, reason: str) -> None:
        try:
            self.repository.set_state(self.session_id, "unavailable", reason)
        except DatabaseError:
            log_event(logger, logging.WARNING, "live.chat.state_unsaved", session=self.session_id)

    def _read(self, stop: Event) -> str:
        """One connection: a reader thread feeds the window while this thread closes seconds and saves them.
        Chat counts as available from its first message, and the window's first seconds are not saved because
        they cannot yet see a full window. A gap between connections stays unobserved instead of reading as
        quiet."""
        try:
            transport = self.transport()
        except ValueError:
            return "chat_unsupported"
        self.repository.set_state(self.session_id, "unknown", "chat_connecting", transport.source)
        window: ChatterWindow | None = None
        saved_from: datetime | None = None
        lock = Lock()
        ended = Event()
        failure: list[str] = []

        def emit(at: datetime, author: str, text: str) -> None:
            nonlocal window, saved_from
            with lock:
                if window is None:
                    window = ChatterWindow(self.clock())
                    saved_from = window.through + timedelta(seconds=window.window)
                window.add(LiveChatMessage(at, author, text))

        def read() -> None:
            try:
                transport.run(emit, ended)
            except ProviderError as error:
                failure.append(error.reason)
            except (OSError, ValueError):
                failure.append("chat_failed")

        reader = Thread(target=read, name=f"chat-{self.session_id}", daemon=True)
        reader.start()
        settle = SETTLE.get(transport.source, TWITCH_SETTLE)
        announced = False
        late_before = self.late

        def flush() -> None:
            nonlocal announced
            now = self.clock()
            with lock:
                if window is None or saved_from is None:
                    return
                values = [
                    (second, value)
                    for second, value in window.close(now - settle)
                    if second >= saved_from
                ]
                through, late = window.through, window.late
            if not announced:
                self.repository.set_state(
                    self.session_id, "available", "chat_connected", transport.source
                )
                announced = True
            self.late = late_before + late
            self.repository.record(self.session_id, values, through, self.late)
            self.repository.prune(self.session_id, now - ACTIVITY_RETENTION)

        try:
            while reader.is_alive() and not stop.wait(FLUSH_SECONDS):
                flush()
        finally:
            ended.set()
            reader.join(timeout=READER_JOIN_SECONDS)
        # Whatever arrived before the connection ended is still saved.
        flush()
        return failure[0] if failure else "chat_closed"


def start_chat(
    repository: LiveChatRepository,
    session_id: str,
    config: WatchConfig,
    broadcast_id: str,
    capture_root: Path,
    stop: Event,
) -> Thread:
    work_dir = capture_root / "chat" / session_id
    ingest = ChatIngest(
        repository,
        session_id,
        lambda: chat_transport(config, broadcast_id, work_dir),
        work_dir if config.provider == "youtube" else None,
    )
    thread = Thread(target=ingest.run, args=(stop,), name=f"chat-ingest-{session_id}", daemon=True)
    thread.start()
    return thread

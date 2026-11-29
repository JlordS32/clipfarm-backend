import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any

from clip_factory.app.live.chat import start_chat
from clip_factory.app.live.observer import stream_providers
from clip_factory.app.live.settings import LiveSettings
from clip_factory.app.worker.process_tree import ProcessTree
from clip_factory.features.capture import (
    CandidateKind,
    CaptureError,
    CaptureLeaseLost,
    CapturePressure,
    CaptureStore,
    FFmpegRecorder,
    MediaInputs,
)
from clip_factory.features.detection import LiveChatRepository, LiveSignalRepository
from clip_factory.features.providers import StreamProvider
from clip_factory.features.streamers import Streamers, WatchConfig
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
RECONNECT_INITIAL_SECONDS = 5
RECONNECT_MAXIMUM_SECONDS = 60
CHAT_JOIN_SECONDS = 15


def _timeline(capture: CaptureStore, session_id: str) -> int:
    segments = capture.segments.list_segments(session_id)
    latest = capture.segments.latest_end_ms(session_id)
    if not segments:
        return latest + (1 if latest else 0)
    last = segments[-1]
    ended = last.anchor_utc + timedelta(milliseconds=last.end_ms - last.start_ms)
    gap = max(1, round((datetime.now(UTC) - ended).total_seconds() * 1000))
    return latest + gap


@dataclass
class _RecorderRun:
    session_id: str
    token: str
    broadcast_id: str
    config: WatchConfig
    epoch: int
    recorder: FFmpegRecorder | None = None
    retry_at: float = 0.0
    backoff: int = RECONNECT_INITIAL_SECONDS
    drain_started: float | None = None
    capture_stopped: bool = False


class RecorderRunner:
    def __init__(
        self,
        streamers: Streamers,
        capture: CaptureStore,
        signals: LiveSignalRepository,
        settings: LiveSettings,
        provider_factory: Callable[[str], StreamProvider] | None = None,
        read_chat: bool = False,
    ) -> None:
        self.streamers = streamers
        self.capture = capture
        self.signals = signals
        self.settings = settings
        self.provider_factory = provider_factory or stream_providers(streamers.db)
        self.read_chat = read_chat

    def run(self, session: dict[str, Any], stop: Event) -> None:
        run = _RecorderRun(
            session_id=session["id"],
            token=session["lease_token"],
            broadcast_id=session["broadcast_id"],
            config=WatchConfig.model_validate(session["config"]),
            epoch=int(session["epoch"]),
        )
        # Chat is read for the whole session, across capture reconnects, and stops with it.
        chat_stop = Event()
        chat = (
            start_chat(
                LiveChatRepository(self.streamers.db),
                run.session_id,
                run.config,
                run.broadcast_id,
                self.settings.capture_root,
                chat_stop,
            )
            if self.read_chat
            else None
        )
        try:
            self.capture.retention.cleanup_orphans(run.session_id, run.epoch, run.token)
            while not stop.is_set():
                draining = self._renew_lease(run)
                if self._relieve_storage_pressure(run):
                    stop.wait(self.settings.tick_seconds)
                    continue
                if (
                    run.recorder is None
                    and not run.capture_stopped
                    and time.monotonic() >= run.retry_at
                ):
                    self._start_recorder(run)
                if run.recorder is not None:
                    self._poll_segments(run, run.recorder)
                if (
                    draining
                    and run.drain_started is not None
                    and self._drain(run, time.monotonic() - run.drain_started)
                ):
                    return
                stop.wait(self.settings.tick_seconds)
        finally:
            if run.recorder is not None:
                self._stop(run.recorder, run.token)
            chat_stop.set()
            if chat is not None:
                chat.join(timeout=CHAT_JOIN_SECONDS)

    def _renew_lease(self, run: _RecorderRun) -> bool:
        if not self.streamers.heartbeat_session(run.session_id, self.settings.node_id, run.token):
            raise CaptureLeaseLost("Recorder lease expired")
        current = self.streamers.get_session(run.session_id)
        if current is None:
            raise CaptureLeaseLost("Recorder session disappeared")
        draining = bool(current["state"] == "draining")
        if draining and run.drain_started is None:
            run.drain_started = time.monotonic()
        return draining

    def _relieve_storage_pressure(self, run: _RecorderRun) -> bool:
        if not self.capture.retention.cleanup(run.session_id, run.token)["pressure"]:
            return False
        self.streamers.record_session_status(run.session_id, run.token, "storage_pressure")
        if run.recorder is not None:
            self._restart_epoch(run)
        return True

    def _start_recorder(self, run: _RecorderRun) -> None:
        try:
            media = self.provider_factory(run.config.provider).resolve(
                run.config.channel_id, run.broadcast_id
            )
            if not self.streamers.session_active(run.session_id, self.settings.node_id, run.token):
                raise CaptureLeaseLost("Recorder lease expired during resolution")
            run.recorder = FFmpegRecorder(
                self.settings.capture_root,
                run.session_id,
                run.epoch,
                MediaInputs(media.video_url, media.audio_url),
                self.settings.capture_policy,
                timeline_start_ms=_timeline(self.capture, run.session_id),
                contain=ProcessTree,
            )
            run.recorder.start()
            self.streamers.record_session_status(run.session_id, run.token, "recording")
        except CaptureLeaseLost:
            raise
        except (OSError, ValueError, RuntimeError) as error:
            log_event(
                logger,
                logging.WARNING,
                "live.media.unresolved",
                session=run.session_id,
                reason=error,
            )
            self._schedule_retry(run)
            self._restart_epoch(run)
            self.streamers.record_session_status(
                run.session_id, run.token, "media_resolution_retry"
            )

    def _poll_segments(self, run: _RecorderRun, recorder: FFmpegRecorder) -> None:
        try:
            segments = recorder.poll()
            for segment in segments:
                self.capture.segments.append(segment, run.token)
            if segments:
                run.backoff = RECONNECT_INITIAL_SECONDS
            if not recorder.running:
                raise CaptureError("Recorder transport closed")
        except CaptureLeaseLost:
            raise
        except (CaptureError, OSError, ValueError) as error:
            log_event(
                logger,
                logging.WARNING,
                "live.transport.failed",
                session=run.session_id,
                reason=error,
            )
            self._restart_epoch(run)
            self._schedule_retry(run)
            reason = (
                "storage_pressure" if isinstance(error, CapturePressure) else "transport_reconnect"
            )
            self.streamers.record_session_status(run.session_id, run.token, reason)

    def _drain(self, run: _RecorderRun, elapsed: float) -> bool:
        """Stop capture once the signal postroll is closed, then close after materialization."""
        policy = self.settings.capture_policy
        pending = self.capture.windows.pending(run.session_id, CandidateKind.SIGNAL)
        latest = self.capture.segments.latest_end_ms(run.session_id)
        target = max((int(row["end_ms"]) for row in pending), default=latest)
        if not run.capture_stopped and (
            (latest >= target and elapsed >= policy.segment_seconds)
            or elapsed >= policy.max_window_seconds
        ):
            if run.recorder is not None:
                self._stop(run.recorder, run.token)
                run.recorder = None
            run.capture_stopped = True
            self.streamers.record_session_status(
                run.session_id, run.token, "awaiting_materialization"
            )
        if not run.capture_stopped:
            return False

        # Postroll that never arrived before capture stopped can no longer be materialized.
        latest = self.capture.segments.latest_end_ms(run.session_id)
        for candidate in pending:
            if candidate["end_ms"] > latest:
                self.capture.windows.release(
                    run.session_id,
                    candidate["candidate_key"],
                    run.token,
                    state="missed",
                    reason="incomplete_postroll_at_end",
                )
        pending = self.capture.windows.pending(run.session_id, CandidateKind.SIGNAL)
        if not self._drain_complete(run.session_id, latest, pending, elapsed):
            return False
        self.streamers.close_session(
            run.session_id, self.settings.node_id, run.token, "capture_policy_stop"
        )
        return True

    def _restart_epoch(self, run: _RecorderRun) -> None:
        if run.recorder is not None:
            self._stop(run.recorder, run.token)
            run.recorder = None
        run.epoch = self._next_epoch(run.session_id, run.token)
        self.capture.retention.cleanup_orphans(run.session_id, run.epoch, run.token)

    def _schedule_retry(self, run: _RecorderRun) -> None:
        run.retry_at = time.monotonic() + run.backoff
        run.backoff = min(RECONNECT_MAXIMUM_SECONDS, run.backoff * 2)

    def _next_epoch(self, session_id: str, token: str) -> int:
        epoch = self.streamers.next_epoch(session_id, token)
        if epoch is None:
            raise CaptureLeaseLost("Recorder lease expired before reconnect")
        return epoch

    def _stop(self, recorder: FFmpegRecorder, token: str) -> None:
        try:
            segments = recorder.stop()
            for segment in segments:
                self.capture.segments.append(segment, token)
        except (CaptureError, OSError, ValueError) as error:
            log_event(logger, logging.WARNING, "live.recorder.stop_dropped", reason=error)

    def _drain_complete(
        self, session_id: str, latest: int, pending: list[dict[str, Any]], elapsed: float
    ) -> bool:
        state = self.signals.get(session_id)
        processed = state.processed_end_ms if state else 0
        if not pending and processed >= latest:
            return True
        return elapsed >= self.settings.capture_policy.window_max_age_seconds

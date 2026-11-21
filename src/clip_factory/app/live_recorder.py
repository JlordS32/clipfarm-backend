import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any

from clip_factory.features.capture import (
    CaptureError,
    CaptureLeaseLost,
    CapturePressure,
    CaptureStore,
    FFmpegRecorder,
    MediaInputs,
)
from clip_factory.features.detection import LiveSignalRepository
from clip_factory.features.providers import StreamProvider
from clip_factory.features.streamers import Streamers, WatchConfig

from .live_observer import provider_for
from .live_settings import LiveSettings
from .process_tree import ProcessTree

RECONNECT_INITIAL_SECONDS = 5
RECONNECT_MAXIMUM_SECONDS = 60


def _timeline(capture: CaptureStore, session_id: str) -> int:
    segments = capture.list_segments(session_id)
    latest = capture.latest_end_ms(session_id)
    if not segments:
        return latest + (1 if latest else 0)
    last = segments[-1]
    ended = last.anchor_utc + timedelta(milliseconds=last.end_ms - last.start_ms)
    gap = max(1, round((datetime.now(UTC) - ended).total_seconds() * 1000))
    return latest + gap


class RecorderRunner:
    def __init__(
        self,
        streamers: Streamers,
        capture: CaptureStore,
        settings: LiveSettings,
        provider_factory: Callable[[str], StreamProvider] = provider_for,
    ) -> None:
        self.streamers = streamers
        self.capture = capture
        self.settings = settings
        self.provider_factory = provider_factory

    def run(self, session: dict[str, Any], stop: Event) -> None:
        session_id, token = session["id"], session["lease_token"]
        config = WatchConfig.model_validate(session["config"])
        recorder: FFmpegRecorder | None = None
        epoch = int(session["epoch"])
        retry_at = 0.0
        backoff = RECONNECT_INITIAL_SECONDS
        drain_started: float | None = None
        capture_stopped = False
        try:
            self.capture.cleanup_orphans(session_id, epoch, token)
            while not stop.is_set():
                if not self.streamers.heartbeat_session(session_id, self.settings.node_id, token):
                    raise CaptureLeaseLost("Recorder lease expired")
                current = self.streamers.get_session(session_id)
                if current is None:
                    raise CaptureLeaseLost("Recorder session disappeared")
                draining = current["state"] == "draining"
                if draining and drain_started is None:
                    drain_started = time.monotonic()
                pressure = self.capture.cleanup(session_id, token)
                if pressure["pressure"]:
                    self.streamers.record_session_status(session_id, token, "storage_pressure")
                    if recorder is not None:
                        self._stop(recorder, token)
                        recorder = None
                        epoch = self._next_epoch(session_id, token)
                        self.capture.cleanup_orphans(session_id, epoch, token)
                    stop.wait(self.settings.tick_seconds)
                    continue
                if recorder is None and not capture_stopped and time.monotonic() >= retry_at:
                    try:
                        media = self.provider_factory(config.provider).resolve(
                            config.channel_id, session["broadcast_id"]
                        )
                        if not self.streamers.session_active(
                            session_id, self.settings.node_id, token
                        ):
                            raise CaptureLeaseLost("Recorder lease expired during resolution")
                        recorder = FFmpegRecorder(
                            self.settings.capture_root,
                            session_id,
                            epoch,
                            MediaInputs(media.video_url, media.audio_url),
                            self.settings.capture_policy,
                            timeline_start_ms=_timeline(self.capture, session_id),
                            contain=ProcessTree,
                        )
                        recorder.start()
                        self.streamers.record_session_status(
                            session_id, token, "recording_chat_unavailable"
                        )
                    except CaptureLeaseLost:
                        raise
                    except (OSError, ValueError, RuntimeError):
                        if recorder is not None:
                            self._stop(recorder, token)
                            recorder = None
                        retry_at = time.monotonic() + backoff
                        backoff = min(RECONNECT_MAXIMUM_SECONDS, backoff * 2)
                        epoch = self._next_epoch(session_id, token)
                        self.capture.cleanup_orphans(session_id, epoch, token)
                        self.streamers.record_session_status(
                            session_id, token, "media_resolution_retry"
                        )
                if recorder is not None:
                    try:
                        segments = recorder.poll()
                        for segment in segments:
                            self.capture.append(segment, token)
                        if segments:
                            backoff = RECONNECT_INITIAL_SECONDS
                        if not recorder.running:
                            raise CaptureError("Recorder transport closed")
                    except CaptureLeaseLost:
                        raise
                    except (CaptureError, OSError, ValueError) as error:
                        self._stop(recorder, token)
                        recorder = None
                        epoch = self._next_epoch(session_id, token)
                        self.capture.cleanup_orphans(session_id, epoch, token)
                        retry_at = time.monotonic() + backoff
                        backoff = min(RECONNECT_MAXIMUM_SECONDS, backoff * 2)
                        reason = (
                            "storage_pressure"
                            if isinstance(error, CapturePressure)
                            else "transport_reconnect"
                        )
                        self.streamers.record_session_status(session_id, token, reason)
                if draining and drain_started is not None:
                    elapsed = time.monotonic() - drain_started
                    pending = [
                        row
                        for row in self.capture.pending_windows(session_id)
                        if row["candidate_key"].startswith("signal-")
                    ]
                    latest = self.capture.latest_end_ms(session_id)
                    target = max((int(row["end_ms"]) for row in pending), default=latest)
                    if not capture_stopped and (
                        (
                            latest >= target
                            and elapsed >= self.settings.capture_policy.segment_seconds
                        )
                        or elapsed >= self.settings.capture_policy.max_window_seconds
                    ):
                        if recorder is not None:
                            self._stop(recorder, token)
                            recorder = None
                        capture_stopped = True
                        self.streamers.record_session_status(
                            session_id, token, "awaiting_materialization"
                        )
                    if capture_stopped:
                        latest = self.capture.latest_end_ms(session_id)
                        for candidate in pending:
                            if candidate["end_ms"] > latest:
                                self.capture.release_window(
                                    session_id,
                                    candidate["candidate_key"],
                                    token,
                                    state="missed",
                                    reason="incomplete_postroll_at_end",
                                )
                        pending = [
                            row
                            for row in self.capture.pending_windows(session_id)
                            if row["candidate_key"].startswith("signal-")
                        ]
                    if capture_stopped and self._drain_complete(
                        session_id, latest, pending, elapsed
                    ):
                        self.streamers.close_session(
                            session_id, self.settings.node_id, token, "capture_policy_stop"
                        )
                        return
                stop.wait(self.settings.tick_seconds)
        finally:
            if recorder is not None:
                self._stop(recorder, token)

    def _next_epoch(self, session_id: str, token: str) -> int:
        epoch = self.streamers.next_epoch(session_id, token)
        if epoch is None:
            raise CaptureLeaseLost("Recorder lease expired before reconnect")
        return epoch

    def _stop(self, recorder: FFmpegRecorder, token: str) -> None:
        try:
            segments = recorder.stop()
            for segment in segments:
                self.capture.append(segment, token)
        except (CaptureError, OSError, ValueError):
            pass

    def _drain_complete(
        self, session_id: str, latest: int, pending: list[dict[str, Any]], elapsed: float
    ) -> bool:
        state = LiveSignalRepository(self.streamers.db).get(session_id)
        processed = state.processed_end_ms if state else 0
        if not pending and processed >= latest:
            return True
        return elapsed >= self.settings.capture_policy.window_max_age_seconds

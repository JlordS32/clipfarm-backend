import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from clip_factory.app.live.recorder import RecorderRunner
from clip_factory.app.live.settings import LiveSettings
from clip_factory.features.capture import CaptureLeaseLost, CapturePolicy, CapturePressure


class ClockStop:
    def __init__(self, tick: float = 1, maximum_waits: int = 30) -> None:
        self.now = 1000.0
        self.stopped = False
        self.waits = 0
        self.tick = tick
        self.maximum_waits = maximum_waits
        self.after_wait: Any = lambda: None

    def is_set(self) -> bool:
        return self.stopped

    def set(self) -> None:
        self.stopped = True

    def wait(self, seconds: float) -> bool:
        self.now += max(seconds, self.tick)
        self.waits += 1
        if self.waits > self.maximum_waits:
            raise AssertionError("Recorder failed to terminate within the bounded test clock")
        self.after_wait()
        return self.stopped


class RecorderHarness:
    def __init__(self, *, draining: bool = False, max_window_seconds: int = 120) -> None:
        self.stop = ClockStop()
        self.session_id = str(uuid4())
        self.token = str(uuid4())
        self.session = {
            "id": self.session_id,
            "lease_token": self.token,
            "epoch": 0,
            "broadcast_id": "public-broadcast",
            "config": {
                "provider": "youtube",
                "channel_id": "@fixture",
                "creator": "Fixture",
                "model": "configured-model",
            },
        }
        self.streamers = MagicMock()
        self.streamers.heartbeat_session.return_value = True
        self.streamers.session_active.return_value = True
        self.streamers.get_session.return_value = {"state": "draining" if draining else "recording"}
        self.streamers.next_epoch.side_effect = range(1, 20)
        self.streamers.close_session.side_effect = lambda *args: self.stop.set()
        self.capture = MagicMock()
        self.capture.retention.cleanup.return_value = {"pressure": False}
        self.capture.retention.cleanup_orphans.return_value = {
            "pressure": False,
            "physical_bytes": 0,
        }
        self.segments: list[Any] = []
        self.pending: list[dict[str, Any]] = []
        self.capture.segments.list_segments.side_effect = lambda _: self.segments[:]
        self.capture.segments.latest_end_ms.side_effect = lambda _: max(
            (segment.end_ms for segment in self.segments), default=0
        )
        self.capture.windows.pending.side_effect = lambda *_: self.pending[:]
        self.capture.segments.append.side_effect = lambda segment, _: self.segments.append(segment)
        self.capture.windows.release.side_effect = self.release
        self.signals = MagicMock()
        self.signals.get.side_effect = lambda _: SimpleNamespace(
            processed_end_ms=self.capture.segments.latest_end_ms(self.session_id)
        )
        self.provider = MagicMock()
        self.provider.resolve.side_effect = [
            SimpleNamespace(
                video_url=f"https://example.com/epoch-{index}?signature=private", audio_url=None
            )
            for index in range(10)
        ]
        self.settings = LiveSettings(
            capture_root=Path("output/test-recorder"),
            node_id="test-node",
            tick_seconds=1,
            capture_policy=CapturePolicy(segment_seconds=1, max_window_seconds=max_window_seconds),
        )
        self.runner = RecorderRunner(
            self.streamers,
            self.capture,
            self.signals,
            self.settings,
            provider_factory=lambda _: self.provider,
        )
        self.recorders: list[MagicMock] = []
        self.inputs: list[Any] = []
        self.on_poll: Any = lambda recorder, index: []
        self.order: list[str] = []

    def release(self, session_id: str, candidate_key: str, token: str, **kwargs: Any) -> None:
        self.pending = [row for row in self.pending if row["candidate_key"] != candidate_key]

    def segment(self, start_ms: int, end_ms: int) -> Any:
        return SimpleNamespace(start_ms=start_ms, end_ms=end_ms, anchor_utc=datetime.now(UTC))

    def factory(self, *args: Any, **kwargs: Any) -> MagicMock:
        self.inputs.append(args[3])
        recorder = MagicMock()
        recorder.running = True
        index = len(self.recorders)
        recorder.poll.side_effect = lambda: self.on_poll(recorder, index)
        recorder.stop.side_effect = lambda: self.order.append(f"stop-{index}") or []
        self.recorders.append(recorder)
        return recorder

    def run(self) -> None:
        with (
            patch(
                "clip_factory.app.live.recorder.time.monotonic", side_effect=lambda: self.stop.now
            ),
            patch("clip_factory.app.live.recorder.FFmpegRecorder", side_effect=self.factory),
        ):
            self.runner.run(self.session, self.stop)  # type: ignore[arg-type]


class LiveRecorderTests(unittest.TestCase):
    def test_lease_loss_stops_native_work_and_final_closed_media_remains_fenced(self) -> None:
        harness = RecorderHarness()
        active = True

        def heartbeat(*args: Any) -> bool:
            nonlocal active
            if harness.recorders:
                active = False
            return active

        def append(segment: Any, token: str) -> None:
            if not active:
                raise CaptureLeaseLost("Lease was lost")
            harness.segments.append(segment)

        harness.streamers.heartbeat_session.side_effect = heartbeat
        harness.capture.segments.append.side_effect = append
        # A closed tail may appear during shutdown, but the database fence rejects it.
        original_factory = harness.factory

        def factory(*args: Any, **kwargs: Any) -> MagicMock:
            recorder = original_factory(*args, **kwargs)
            recorder.stop.side_effect = lambda: [harness.segment(0, 15000)]
            return recorder

        harness.factory = factory  # type: ignore[method-assign]
        with self.assertRaises(CaptureLeaseLost):
            harness.run()
        harness.recorders[0].stop.assert_called_once()
        self.assertEqual(harness.segments, [])
        harness.streamers.close_session.assert_not_called()
        self.assertEqual(harness.provider.resolve.call_count, 1)

    def test_native_byte_pressure_cleans_failed_epoch_before_bounded_retry(self) -> None:
        harness = RecorderHarness()
        orphaned = False

        def poll(recorder: MagicMock, index: int) -> list[Any]:
            nonlocal orphaned
            harness.order.append(f"poll-{index}")
            if index == 0:
                orphaned = True
                raise CapturePressure("Native byte budget exceeded")
            self.assertFalse(orphaned, "Failed capture bytes must be reclaimed before restarting")
            harness.stop.set()
            return []

        def cleanup(session: str, epoch: int, token: str) -> dict[str, Any]:
            nonlocal orphaned
            harness.order.append(f"cleanup-{epoch}")
            if epoch > 0:
                orphaned = False
            return {"pressure": False, "physical_bytes": 0}

        harness.on_poll = poll
        harness.capture.retention.cleanup_orphans.side_effect = cleanup
        harness.run()
        self.assertEqual(len(harness.recorders), 2)
        self.assertLess(harness.order.index("stop-0"), harness.order.index("cleanup-1"))
        self.assertLess(harness.order.index("cleanup-1"), harness.order.index("poll-1"))
        self.assertGreaterEqual(harness.stop.now - 1000, 5)
        self.assertIn(
            "storage_pressure",
            [call.args[2] for call in harness.streamers.record_session_status.call_args_list],
        )
        harness.streamers.next_epoch.assert_called_once_with(harness.session_id, harness.token)

    def test_cleared_shared_storage_pressure_resumes_directly_in_a_fresh_epoch(self) -> None:
        harness = RecorderHarness()
        cleanup_calls = 0
        started_epochs: list[int] = []
        attempted_epochs: list[int] = []
        original_factory = harness.factory

        def cleanup(*args: Any) -> dict[str, bool]:
            nonlocal cleanup_calls
            cleanup_calls += 1
            return {"pressure": cleanup_calls == 2}

        def factory(*args: Any, **kwargs: Any) -> MagicMock:
            recorder = original_factory(*args, **kwargs)
            epoch = args[2]
            attempted_epochs.append(epoch)

            def start() -> None:
                if epoch in started_epochs:
                    raise FileExistsError("An existing capture epoch cannot be reused")
                started_epochs.append(epoch)

            recorder.start.side_effect = start
            return recorder

        def poll(recorder: MagicMock, index: int) -> list[Any]:
            if index > 0:
                harness.stop.set()
            return []

        harness.capture.retention.cleanup.side_effect = cleanup
        harness.factory = factory  # type: ignore[method-assign]
        harness.on_poll = poll
        harness.run()
        self.assertEqual(attempted_epochs, [0, 1])
        self.assertEqual(started_epochs, [0, 1])
        self.assertEqual(harness.provider.resolve.call_count, 2)
        harness.recorders[0].stop.assert_called_once()
        harness.capture.retention.cleanup_orphans.assert_any_call(
            harness.session_id, 1, harness.token
        )
        harness.streamers.next_epoch.assert_called_once_with(harness.session_id, harness.token)
        self.assertNotIn(
            "media_resolution_retry",
            [call.args[2] for call in harness.streamers.record_session_status.call_args_list],
        )

    def test_transport_eof_reconnects_with_new_epoch_and_fresh_playback_resolution(self) -> None:
        harness = RecorderHarness()

        def poll(recorder: MagicMock, index: int) -> list[Any]:
            if index == 0:
                recorder.running = False
            else:
                harness.stop.set()
            return []

        harness.on_poll = poll
        harness.run()
        self.assertEqual(harness.provider.resolve.call_count, 2)
        self.assertEqual(
            [inputs.video_url for inputs in harness.inputs],
            [
                "https://example.com/epoch-0?signature=private",
                "https://example.com/epoch-1?signature=private",
            ],
        )
        harness.capture.retention.cleanup_orphans.assert_any_call(
            harness.session_id, 1, harness.token
        )
        self.assertIn(
            "transport_reconnect",
            [call.args[2] for call in harness.streamers.record_session_status.call_args_list],
        )
        self.assertEqual(len(harness.recorders), 2)

    def test_drain_captures_postroll_then_waits_for_materializer_before_closing(self) -> None:
        harness = RecorderHarness(draining=True)
        harness.pending = [{"candidate_key": "signal-test", "end_ms": 30000}]
        poll_count = 0

        def poll(recorder: MagicMock, index: int) -> list[Any]:
            nonlocal poll_count
            poll_count += 1
            self.assertLessEqual(poll_count, 2, "Capture should stop when the postroll is closed")
            return [harness.segment((poll_count - 1) * 15000, poll_count * 15000)]

        def after_wait() -> None:
            if harness.recorders and harness.recorders[0].stop.called:
                self.assertEqual(poll_count, 2)
                harness.streamers.close_session.assert_not_called()
                harness.pending = []

        harness.on_poll = poll
        harness.stop.after_wait = after_wait
        harness.run()
        self.assertEqual(poll_count, 2)
        harness.recorders[0].stop.assert_called_once()
        harness.capture.windows.release.assert_not_called()
        harness.streamers.close_session.assert_called_once()

    def test_unavailable_final_postroll_is_marked_missed_instead_of_materialized(self) -> None:
        harness = RecorderHarness(draining=True, max_window_seconds=2)
        harness.pending = [{"candidate_key": "signal-test", "end_ms": 30000}]
        calls = 0

        def poll(recorder: MagicMock, index: int) -> list[Any]:
            nonlocal calls
            calls += 1
            return [harness.segment(0, 15000)] if calls == 1 else []

        harness.on_poll = poll
        harness.run()
        harness.capture.windows.release.assert_called_once_with(
            harness.session_id,
            "signal-test",
            harness.token,
            state="missed",
            reason="incomplete_postroll_at_end",
        )
        harness.streamers.close_session.assert_called_once()

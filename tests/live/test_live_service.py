import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
from support.postgres import IsolatedSchema

from clip_factory.app.live.materializer import materialize_session
from clip_factory.app.live.moments import detect_session
from clip_factory.app.live.selection import select_moments
from clip_factory.app.live.service import live_status, process_live_once
from clip_factory.app.live.settings import LiveSettings
from clip_factory.app.live.supervised import live_tick
from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.process_tree import ProcessTree
from clip_factory.features.capture import (
    CaptureLeaseLost,
    CapturePolicy,
    CaptureStore,
    FFmpegRecorder,
    MediaInputs,
)
from clip_factory.features.detection import LiveSignalPolicy, LiveSignalRepository
from clip_factory.features.imports import SourceRegistrar
from clip_factory.features.jobs import JobQueue
from clip_factory.features.processing import inspect_media
from clip_factory.features.settings import SettingsPatch, SettingsStore
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.features.streamers import (
    CaptureSessionLedger,
    Observation,
    Streamers,
    WatchConfig,
    validate_capture_lease,
)


@unittest.skipUnless(
    os.getenv("CLIPFARM_TEST_DATABASE_URL") and shutil.which("ffmpeg") and shutil.which("ffprobe"),
    "Requires disposable PostgreSQL and native media tools",
)
class LiveServiceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.fixture_root = tempfile.TemporaryDirectory()
        cls.video = Path(cls.fixture_root.name) / "video.mp4"
        cls.audio = Path(cls.fixture_root.name) / "audio.wav"
        sample_rate = 16000
        times = np.arange(sample_rate * 60) / sample_rate
        amplitude = np.where((times >= 20) & (times < 23), 0.6, 0.005)
        samples = (amplitude * np.sin(2 * np.pi * 440 * times) * 32767).astype(np.int16)
        with wave.open(str(cls.audio), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(sample_rate)
            output.writeframes(samples.tobytes())
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=160x90:rate=5",
                "-t",
                "60",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-g",
                "5",
                str(cls.video),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        cls.isolated = IsolatedSchema("live_service_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()
        cls.fixture_root.cleanup()

    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        with self.db.connection() as connection:
            connection.execute(
                "TRUNCATE watched_channels,streams,account_state,observer_leadership,"
                "streamer_profiles CASCADE"
            )
            connection.execute("INSERT INTO account_state(id) VALUES(1)")
            connection.execute("INSERT INTO observer_leadership(id) VALUES(1)")
        self.streamers = Streamers(self.db)
        self.watch = self.streamers.upsert_watch(
            WatchConfig(
                provider="youtube",
                channel_id="@nativefixture",
                creator="Native fixture",
                model="test-model",
                allowed_categories=("GTA",),
            )
        )
        token = self.streamers.acquire_leadership("observer")
        self.assertIsNotNone(token)
        self.streamers.record_observation(
            self.watch["id"],
            Observation(
                state="live",
                broadcast_id="native-fixture",
                original_url="https://www.youtube.com/watch?v=native-fixture",
                category="GTA",
                chat_state="unavailable",
            ),
            "observer",
            token,
        )
        self.streamers.reconcile()
        self.session = self.streamers.claim_session("node")
        self.assertIsNotNone(self.session)
        self.policy = CapturePolicy(segment_seconds=5)
        self.capture = CaptureStore(
            self.db,
            self.root / "capture",
            self.policy,
            validate_capture_lease,
            CaptureSessionLedger(),
        )
        self.queue = JobQueue(self.db)
        self.artifacts = FilesystemArtifactStore(self.root / "artifacts", 64 * 1024**2)
        self.registrar = SourceRegistrar(
            self.queue,
            self.artifacts,
            self.root / "work",
            upload_limit_bytes=32 * 1024**2,
            storage_limit_bytes=64 * 1024**2,
        )
        self.signals = LiveSignalRepository(self.db)

    def record(self, *, omitted_sequence: int | None = None):
        recorder = FFmpegRecorder(
            self.capture.root,
            self.session["id"],
            self.session["epoch"],
            MediaInputs(self.video, self.audio),
            self.policy,
            contain=ProcessTree,
        )
        self.addCleanup(recorder.stop)
        recorder.start()
        segments = []
        deadline = time.monotonic() + 15
        while recorder.running and time.monotonic() < deadline:
            segments.extend(recorder.poll())
            time.sleep(0.02)
        segments.extend(recorder.stop())
        self.assertFalse(recorder.running)
        self.assertGreaterEqual(len(segments), 12)
        for segment in segments:
            if segment.sequence != omitted_sequence:
                self.capture.segments.append(segment, self.session["lease_token"])
        self.assertGreaterEqual(self.capture.segments.latest_end_ms(self.session["id"]), 59000)
        return segments

    def test_native_capture_detection_materialization_enters_saved_source_queue(self) -> None:
        self.record()
        session_id = self.session["id"]
        for _ in range(5):
            if not detect_session(self.signals, self.capture, self.session, self.root / "analysis"):
                break
        pending = self.capture.windows.pending(session_id)
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["evidence"]["selection"], "held")
        # Held until ranked; a stream that has ended ranks what it holds straight away.
        self.assertEqual(
            materialize_session(self.capture, self.registrar, self.session, self.root / "work"), 0
        )
        with self.signals.locked(session_id) as state:
            assert state is not None
            kept = select_moments(
                self.capture,
                {**self.session, "state": "draining"},
                state,
                LiveSignalPolicy(),
                self.capture.segments.latest_end_ms(session_id),
            )
        self.assertEqual(kept, 1)
        candidate = self.capture.windows.pending(session_id)[0]
        self.assertEqual(candidate["evidence"]["chat"], "unavailable")
        signal = candidate["evidence"]["latest_signal"]
        self.assertEqual(signal["kind"], "audio")
        self.assertTrue(19000 <= signal["at_ms"] <= 24000)
        self.assertGreaterEqual(candidate["end_ms"] - candidate["start_ms"], 44000)
        self.assertEqual(
            materialize_session(self.capture, self.registrar, self.session, self.root / "work"), 1
        )
        self.assertEqual(self.capture.windows.pending(session_id), [])
        runs = self.queue.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["state"], "queued")
        metadata = runs[0]["source_metadata"]
        source = json.loads(self.artifacts.path_for(runs[0]["source_id"]).read_text())
        context = source["capture_context"]
        self.assertEqual(context["session_id"], session_id)
        self.assertEqual(context["broadcast_id"], "native-fixture")
        self.assertEqual(
            (context["start_ms"], context["end_ms"]), (candidate["start_ms"], candidate["end_ms"])
        )
        self.assertEqual(source["credit"]["original_url"], self.session["original_url"])
        self.assertIsNone(source["credit"]["broadcast_offset_ms"])
        media = inspect_media(self.artifacts.path_for(source["media_artifact_id"]))
        self.assertTrue(media.has_audio)
        self.assertLessEqual(
            abs(media.duration_ms - (context["end_ms"] - context["start_ms"])), 250
        )
        self.assertEqual(metadata["capture_context"], context)
        self.assertEqual(
            materialize_session(self.capture, self.registrar, self.session, self.root / "work"), 0
        )
        self.assertEqual(
            detect_session(self.signals, self.capture, self.session, self.root / "analysis"), 0
        )
        self.assertEqual(len(self.queue.list_runs()), 1)
        with self.db.connection() as connection:
            self.assertEqual(
                connection.execute("SELECT count(*) AS count FROM invocations").fetchone()["count"],
                0,
            )
            window = connection.execute(
                "SELECT state,source_id,run_id FROM capture_windows WHERE candidate_key=%s",
                (candidate["candidate_key"],),
            ).fetchone()
        self.assertEqual(window["state"], "materialized")
        self.assertEqual(window["source_id"], runs[0]["source_id"])
        self.assertEqual(window["run_id"], runs[0]["id"])

    def test_lease_loss_at_queue_admission_cannot_register_stale_materialization(self) -> None:
        self.record()
        self.capture.windows.pin(
            self.session["id"], "signal-0-20000", 10000, 30000, self.session["lease_token"]
        )
        submit = self.queue.submit

        def lose_lease(*args, **kwargs):
            with self.db.connection() as connection:
                connection.execute(
                    "UPDATE capture_sessions SET lease_until=clock_timestamp()-interval '1 second' WHERE id=%s",
                    (self.session["id"],),
                )
            return submit(*args, **kwargs)

        with (
            patch.object(self.queue, "submit", side_effect=lose_lease),
            self.assertRaises(CaptureLeaseLost),
        ):
            materialize_session(self.capture, self.registrar, self.session, self.root / "work")
        self.assertEqual(self.queue.list_runs(), [])
        self.assertEqual(len(self.capture.windows.pending(self.session["id"])), 1)
        self.assertTrue(self.capture.segments.list_segments(self.session["id"])[0].path.exists())

    def test_missing_segment_marks_candidate_missed_without_silent_join(self) -> None:
        self.record(omitted_sequence=4)
        self.capture.windows.pin(
            self.session["id"], "signal-0-20000", 15000, 30000, self.session["lease_token"]
        )
        self.assertEqual(
            materialize_session(self.capture, self.registrar, self.session, self.root / "work"), 0
        )
        self.assertEqual(self.queue.list_runs(), [])
        with self.db.connection() as connection:
            window = connection.execute(
                "SELECT state,reason FROM capture_windows WHERE candidate_key='signal-0-20000'"
            ).fetchone()
        self.assertEqual(window["state"], "missed")
        self.assertEqual(window["reason"], "source_gap_or_expired")

    def test_paused_candidate_admission_does_not_stop_independent_capture(self) -> None:
        self.streamers.set_enabled(self.watch["id"], False, candidates_only=True)
        current = self.streamers.get_session(self.session["id"])
        self.record()
        detect_session(self.signals, self.capture, current, self.root / "analysis")
        self.assertEqual(self.capture.windows.pending(self.session["id"]), [])
        self.assertEqual(self.queue.list_runs(), [])
        self.assertEqual(self.streamers.get_session(self.session["id"])["state"], "recording")
        with self.db.connection() as connection:
            state = connection.execute(
                "SELECT state FROM live_signal_state WHERE session_id=%s", (self.session["id"],)
            ).fetchone()["state"]
        self.assertEqual(state["last_issue"], "candidate_admission_paused")
        self.assertGreaterEqual(state["processed_end_ms"], 59000)

    def test_the_supervised_live_loop_checks_channels_only_while_switched_on(self) -> None:
        service = ServiceSettings(
            database_url="unused-existing-test-connection",
            artifact_root=self.artifacts.root,
            work_root=self.root / "work",
            storage_limit_bytes=64 * 1024**2,
            upload_limit_bytes=32 * 1024**2,
        )
        settings = LiveSettings(
            capture_root=self.capture.root, node_id="node", capture_policy=self.policy
        )
        checked: list[str] = []

        def observe(streamers: object, owner: str) -> int:
            checked.append(owner)
            return 1

        off = live_tick(self.db, service, settings, "owner", observe)
        self.assertEqual((off["live_enabled"], checked), (False, []))
        SettingsStore(self.db).update(service.operational(), SettingsPatch(live_enabled=True))
        on = live_tick(self.db, service, settings, "owner", observe)
        self.assertEqual(
            (on["live_enabled"], on["observed_channels"], checked), (True, 1, ["owner"])
        )

    def test_live_application_tick_and_status_use_same_durable_state(self) -> None:
        self.record()
        # The stream has ended, so its held moment is ranked as soon as analysis has caught up.
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE capture_sessions SET state='draining' WHERE id=%s", (self.session["id"],)
            )
        service = ServiceSettings(
            database_url="unused-existing-test-connection",
            artifact_root=self.artifacts.root,
            work_root=self.root / "work",
            storage_limit_bytes=64 * 1024**2,
            upload_limit_bytes=32 * 1024**2,
        )
        settings = LiveSettings(
            capture_root=self.capture.root, node_id="node", capture_policy=self.policy
        )
        submitted = 0
        for _ in range(5):
            result = process_live_once(self.db, service, settings)
            submitted += result["submitted_candidates"]
            if result["processed_segments"] == 0:
                break
        self.assertEqual(submitted, 1)
        self.assertEqual(len(self.queue.list_runs()), 1)
        status = live_status(self.db, settings)
        self.assertEqual(status["chat_capability"], "anonymous_live_chat")
        self.assertEqual(
            status["sessions"][0]["chat"], {"availability": "unknown", "reason": "chat_not_started"}
        )
        self.assertEqual(status["watches"][0]["observed_state"], "live")
        self.assertEqual(status["sessions"][0]["id"], self.session["id"])
        self.assertGreaterEqual(status["sessions"][0]["capture"]["segments"]["latest_ms"], 59000)
        self.assertGreaterEqual(status["sessions"][0]["detector"]["processed_end_ms"], 59000)

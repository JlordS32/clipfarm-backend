import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.worker.process_tree import ProcessTree
from clip_factory.features.capture import (
    CaptureLeaseLost,
    CapturePolicy,
    CapturePressure,
    CaptureStore,
    ClosedSegment,
    FFmpegRecorder,
    MediaInputs,
    WindowUnavailable,
    contiguous_window,
    materialize_window,
)
from clip_factory.features.processing import inspect_media
from clip_factory.features.streamers import (
    CaptureSessionLedger,
    Streamers,
    validate_capture_lease,
)


class CaptureContractsTests(unittest.TestCase):
    def test_inputs_hide_urls_and_reject_unsupported_transports(self) -> None:
        inputs = MediaInputs("https://example.com/media?token=private")
        self.assertNotIn("private", repr(inputs))
        for url in ("file:///secret", "http://user:password@example.com/video", "pipe:0"):
            with self.assertRaises(ValueError):
                MediaInputs(url)

    def test_gap_and_epoch_transition_are_not_silently_concatenated(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "segment.mkv"
            path.write_bytes(b"x")
            session = str(uuid4())

            def segment(epoch: int, sequence: int, start: int, end: int) -> ClosedSegment:
                return ClosedSegment(
                    session, epoch, sequence, start, end, path, datetime.now(UTC), 1
                )

            initial = segment(0, 0, 0, 15000)
            for following in (
                segment(1, 0, 15000, 30000),
                segment(0, 1, 17000, 32000),
                segment(0, 2, 15000, 30000),
            ):
                with self.assertRaises(WindowUnavailable):
                    contiguous_window([initial, following], 10000, 20000)

    def test_a_source_timestamp_jump_does_not_leap_the_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            anchor = datetime(2026, 11, 30, 9, 32, tzinfo=UTC)
            source = Path(scratch) / "source.mp4"
            source.write_bytes(b"x")
            recorder = FFmpegRecorder(
                Path(scratch),
                str(uuid4()),
                0,
                MediaInputs(source),
                CapturePolicy(),
                timeline_start_ms=5000,
                anchor_utc=anchor,
            )
            recorder.directory.mkdir(parents=True)
            # As Twitch showed it: two minutes in, an ad break restarts the clock about 2 h 14 min ahead.
            rows = [
                (0, 0.0, 16.067),
                (1, 16.067, 30.067),
                (2, 8085.933, 8087.933),
                (3, 8087.933, 8089.5),
            ]
            for sequence, _, _ in rows:
                (recorder.directory / f"segment-{sequence:09d}.mkv").write_bytes(b"x")
            recorder.list_path.write_text(
                "".join(
                    f"segment-{sequence:09d}.mkv,{start},{end}\n"
                    for sequence, start, end in rows[:3]
                )
            )
            first = recorder._closed()
            recorder.list_path.write_text(
                "".join(
                    f"segment-{sequence:09d}.mkv,{start},{end}\n" for sequence, start, end in rows
                )
            )
            later = recorder._closed()
        timeline = [(segment.start_ms, segment.end_ms) for segment in first + later]
        self.assertEqual(timeline, [(5000, 21067), (21067, 35067), (35067, 37067), (37067, 38634)])
        self.assertEqual(later[0].anchor_utc, anchor + timedelta(milliseconds=32067))


@unittest.skipUnless(
    shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires native media tools"
)
class NativeCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.video = self.root / "video.mp4"
        self.audio = self.root / "audio.m4a"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=160x90:rate=10",
                "-t",
                "4",
                "-an",
                "-c:v",
                "libx264",
                "-g",
                "10",
                str(self.video),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000",
                "-t",
                "4",
                "-c:a",
                "aac",
                str(self.audio),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )

    def test_separate_video_audio_closed_segments_and_materialization(self) -> None:
        recorder = FFmpegRecorder(
            self.root / "capture",
            str(uuid4()),
            0,
            MediaInputs(self.video, self.audio),
            CapturePolicy(segment_seconds=1),
            contain=ProcessTree,
        )
        self.addCleanup(recorder.stop)
        recorder.start()
        segments = []
        deadline = time.monotonic() + 15
        while recorder.running and time.monotonic() < deadline:
            segments.extend(recorder.poll())
            time.sleep(0.05)
        segments.extend(recorder.stop())
        self.assertFalse(recorder.running)
        self.assertGreaterEqual(len(segments), 3)
        self.assertEqual(len({segment.key for segment in segments}), len(segments))
        output = materialize_window(segments, 1000, 3000, self.root / "source.mp4")
        media = inspect_media(output)
        self.assertTrue(media.has_audio)
        self.assertLessEqual(abs(media.duration_ms - 2000), 250)
        with self.assertRaises(ValueError):
            materialize_window(segments, 1000, 3000, output)

    def test_stop_releases_native_capture_and_never_reuses_epoch_directory(self) -> None:
        session = str(uuid4())
        recorder = FFmpegRecorder(
            self.root / "capture",
            session,
            0,
            MediaInputs(self.video),
            CapturePolicy(segment_seconds=1),
            contain=ProcessTree,
            realtime=True,
        )
        self.addCleanup(recorder.stop)
        recorder.start()
        time.sleep(0.3)
        recorder.stop()
        self.assertFalse(recorder.running)
        duplicate = FFmpegRecorder(
            self.root / "capture", session, 0, MediaInputs(self.video), CapturePolicy()
        )
        with self.assertRaises(FileExistsError):
            duplicate.start()

    def test_capture_continues_past_bounded_manifest_history(self) -> None:
        extended = self.root / "extended.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=160x90:rate=1",
                "-t",
                "104",
                "-c:v",
                "libx264",
                "-g",
                "1",
                str(extended),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        recorder = FFmpegRecorder(
            self.root / "capture",
            str(uuid4()),
            0,
            MediaInputs(extended),
            CapturePolicy(segment_seconds=1),
            contain=ProcessTree,
        )
        self.addCleanup(recorder.stop)
        recorder.start()
        deadline = time.monotonic() + 15
        while recorder.running and time.monotonic() < deadline:
            time.sleep(0.05)
        segments = recorder.stop()
        self.assertGreaterEqual(max(segment.sequence for segment in segments), 103)
        self.assertLessEqual(len(recorder.list_path.read_text().splitlines()), 100)
        self.assertEqual(len(list(recorder.directory.glob("segment-*.mkv"))), 104)

    def test_inflight_unregistered_media_counts_toward_recorder_byte_limit(self) -> None:
        recorder = FFmpegRecorder(
            self.root / "capture",
            str(uuid4()),
            0,
            MediaInputs(self.video),
            CapturePolicy(segment_seconds=1, max_segment_bytes=1024**2, max_bytes=2 * 1024**2),
            contain=ProcessTree,
            realtime=True,
        )
        self.addCleanup(recorder.stop)
        recorder.start()
        (recorder.directory / "segment-999999999.mkv").write_bytes(b"x" * (1024**2 + 1))
        with self.assertRaises(CapturePressure):
            recorder.poll()
        self.assertFalse(recorder.running)


@requires_postgres
class CaptureStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("capture_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.root = Path(self.scratch.name)
        self.session = str(uuid4())
        self.token = str(uuid4())
        with self.db.connection() as connection:
            connection.execute("TRUNCATE watched_channels CASCADE")
            connection.execute(
                "INSERT INTO watched_channels(id,provider,channel_id,config) "
                "VALUES('watch','youtube','@fixture','{}')"
            )
            connection.execute(
                "INSERT INTO capture_sessions(id,watch_id,provider,broadcast_id,original_url,"
                "creator,model,state,node_id,lease_token,lease_until,epoch) "
                "VALUES(%s,'watch','youtube','fixture','https://www.youtube.com/watch?v=fixture',"
                "'fixture','test','recording','node',%s,now()+interval '1 hour',0)",
                (self.session, self.token),
            )
        self.policy = CapturePolicy(
            rolling_seconds=30, max_bytes=1024**2, max_segment_bytes=1024**2
        )
        self.store = CaptureStore(
            self.db, self.root, self.policy, validate_capture_lease, CaptureSessionLedger()
        )
        self.streamers = Streamers(self.db)

    def segment(
        self, sequence: int, *, epoch: int = 0, start_ms: int | None = None, size: int = 100
    ) -> ClosedSegment:
        path = self.root / self.session / str(epoch) / f"segment-{sequence:09d}.mkv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        start_ms = sequence * 15000 if start_ms is None else start_ms
        return ClosedSegment(
            self.session, epoch, sequence, start_ms, start_ms + 15000, path, datetime.now(UTC), size
        )

    def test_future_postroll_pins_survive_cleanup_and_release_only_after_registration(self) -> None:
        first = self.segment(0)
        self.store.segments.append(first, self.token)
        self.store.windows.pin(self.session, "candidate", 0, 30000, self.token, {"signal": "test"})
        with self.assertRaises(WindowUnavailable):
            self.store.windows.segments_for(self.session, "candidate")
        for index in range(1, 5):
            self.store.segments.append(self.segment(index), self.token)
        self.store.retention.cleanup(self.session, self.token)
        self.assertTrue(first.path.exists())
        self.assertEqual(len(self.store.windows.segments_for(self.session, "candidate")), 2)
        self.store.windows.release(
            self.session, "candidate", self.token, source_id="immutable", run_id="run"
        )
        self.store.retention.cleanup(self.session, self.token)
        self.assertFalse(first.path.exists())
        self.assertEqual(len(self.store.windows.pending(self.session)), 0)

    def test_analysis_pin_has_one_reserved_slot_beyond_candidate_capacity(self) -> None:
        bounded = CaptureStore(
            self.db,
            self.root,
            self.policy.model_copy(update={"max_pending_windows": 1}),
            validate_capture_lease,
            CaptureSessionLedger(),
        )
        bounded.windows.pin(self.session, "analysis-0-0", 0, 15000, self.token)
        bounded.windows.pin(self.session, "candidate", 0, 30000, self.token)
        with self.assertRaises(CapturePressure):
            bounded.windows.pin(self.session, "analysis-0-1", 15000, 30000, self.token)
        with self.assertRaises(CapturePressure):
            bounded.windows.pin(self.session, "other", 0, 30000, self.token)

    def test_stale_lease_cannot_append_pin_release_or_cleanup(self) -> None:
        first = self.segment(0)
        self.store.segments.append(first, self.token)
        self.store.windows.pin(self.session, "candidate", 0, 15000, self.token)
        for command in (
            lambda: self.store.segments.append(self.segment(1), "stale"),
            lambda: self.store.windows.pin(self.session, "other", 0, 15000, "stale"),
            lambda: self.store.windows.release(self.session, "candidate", "stale"),
            lambda: self.store.retention.cleanup(self.session, "stale"),
        ):
            with self.assertRaises(CaptureLeaseLost):
                command()
        self.assertTrue(first.path.exists())

    def test_byte_pressure_never_evicts_pins_and_pending_capacity_is_bounded(self) -> None:
        for index in range(3):
            self.store.segments.append(self.segment(index, size=500000), self.token)
        self.store.windows.pin(self.session, "candidate", 0, 45000, self.token)
        result = self.store.retention.cleanup(self.session, self.token)
        self.assertTrue(result["pressure"])
        self.assertEqual(len(self.store.segments.list_segments(self.session)), 3)
        bounded = CaptureStore(
            self.db,
            self.root,
            self.policy.model_copy(update={"max_pending_windows": 1}),
            validate_capture_lease,
            CaptureSessionLedger(),
        )
        with self.assertRaises(CapturePressure):
            bounded.windows.pin(self.session, "other", 0, 15000, self.token)
        self.store.windows.release(
            self.session, "candidate", self.token, state="missed", reason="capacity"
        )
        self.assertFalse(self.store.retention.cleanup(self.session, self.token)["pressure"])

    def test_epoch_reset_and_gap_are_explicit_and_candidate_merge_is_bounded(self) -> None:
        self.store.segments.append(self.segment(0), self.token)
        self.store.segments.append(self.segment(0, epoch=1, start_ms=17000), self.token)
        self.store.windows.pin(self.session, "candidate", 10000, 30000, self.token)
        with self.assertRaises(WindowUnavailable):
            self.store.windows.segments_for(self.session, "candidate")
        self.assertTrue(
            self.store.windows.extend(
                self.session, "candidate", 40000, self.token, {"merged": True}
            )
        )
        self.assertEqual(self.store.windows.pending(self.session)[0]["end_ms"], 40000)
        with self.assertRaises(ValueError):
            self.store.windows.extend(self.session, "candidate", 150000, self.token)
        with self.assertRaises(ValueError):
            self.store.segments.append(self.segment(1, epoch=1, start_ms=10000), self.token)

    def test_expired_postroll_is_visible_and_unpins_input(self) -> None:
        for index in range(5):
            self.store.segments.append(self.segment(index), self.token)
        self.store.windows.pin(self.session, "candidate", 0, 30000, self.token)
        with self.db.connection() as connection:
            connection.execute("UPDATE capture_windows SET updated_at=now()-interval '1 day'")
        result = self.store.retention.cleanup(self.session, self.token)
        self.assertEqual(result["expired_windows"], 1)
        self.assertFalse(self.store.segments.list_segments(self.session)[0].start_ms == 0)
        with self.db.connection() as connection:
            row = connection.execute("SELECT state,reason FROM capture_windows").fetchone()
        self.assertEqual(row["state"], "expired")
        self.assertEqual(row["reason"], "postroll_or_materializer_timeout")

    def test_materializer_renewal_protects_nearly_expired_window(self) -> None:
        for index in range(5):
            self.store.segments.append(self.segment(index), self.token)
        self.store.windows.pin(self.session, "candidate", 0, 30000, self.token)
        with self.db.connection() as connection:
            connection.execute("UPDATE capture_windows SET updated_at=now()-interval '1 day'")
        self.assertTrue(self.store.windows.renew(self.session, "candidate", self.token))
        self.store.retention.cleanup(self.session, self.token)
        self.assertEqual(len(self.store.windows.segments_for(self.session, "candidate")), 2)

    def test_retired_cleanup_preserves_pins_then_reclaims_all_raw_and_orphaned_media(self) -> None:
        first = self.segment(0)
        self.store.segments.append(first, self.token)
        self.store.segments.append(self.segment(1), self.token)
        orphan = self.segment(2)
        self.store.windows.pin(self.session, "pending", 0, 15000, self.token)
        self.assertFalse(self.store.retention.cleanup_retired(self.session)["retired"])
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE capture_sessions SET state='ended',lease_until=NULL WHERE id=%s",
                (self.session,),
            )
        result = self.store.retention.cleanup_retired(self.session)
        self.assertTrue(result["retired"])
        self.assertEqual(result["removed_segments"], 1)
        self.assertTrue(first.path.exists())
        self.assertFalse(orphan.path.exists())
        self.assertEqual(self.streamers.retired_sessions("node"), [self.session])
        self.assertEqual(self.streamers.retired_sessions("different-node"), [])
        with self.db.connection() as connection:
            connection.execute("UPDATE capture_windows SET created_at=now()-interval '1 day'")
        self.assertEqual(self.store.retention.cleanup_retired(self.session)["expired_windows"], 1)
        self.assertEqual(self.store.segments.list_segments(self.session), [])
        self.assertFalse(first.path.exists())
        self.assertEqual(self.streamers.retired_sessions("node"), [])

    def test_retired_session_without_registered_media_is_cleaned_once(self) -> None:
        orphan = self.segment(0)
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE capture_sessions SET state='ended',lease_until=NULL WHERE id=%s",
                (self.session,),
            )
        self.assertEqual(self.streamers.retired_sessions("node", limit=1), [self.session])
        self.store.retention.cleanup_retired(self.session)
        self.assertFalse(orphan.path.exists())
        self.assertEqual(self.streamers.retired_sessions("node"), [])
        with self.assertRaises(ValueError):
            self.streamers.retired_sessions("node", limit=0)

    def test_reconnect_orphan_cleanup_preserves_registered_and_current_epoch_files(self) -> None:
        registered = self.segment(0)
        self.store.segments.append(registered, self.token)
        orphan = self.segment(1, size=1024**2 + 1)
        current = self.segment(0, epoch=1, start_ms=17000, size=100)
        with self.db.connection() as connection:
            connection.execute("UPDATE capture_sessions SET epoch=1 WHERE id=%s", (self.session,))
        result = self.store.retention.cleanup_orphans(self.session, 1, self.token)
        self.assertEqual(result["removed_orphans"], 1)
        self.assertFalse(orphan.path.exists())
        self.assertTrue(registered.path.exists())
        self.assertTrue(current.path.exists())
        self.assertEqual(result["physical_bytes"], 200)
        with self.assertRaises(CaptureLeaseLost):
            self.store.retention.cleanup_orphans(self.session, 1, "stale")
        with self.assertRaises(ValueError):
            self.store.retention.cleanup_orphans(self.session, 0, self.token)

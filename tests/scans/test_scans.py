import itertools
import json
import shutil
import subprocess
import tempfile
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.detection import DEFAULT_DETECTOR_ID, DEFAULT_RANKER_ID, SignalProposal
from clip_factory.features.editorial import CLAUDE_RUNTIME, RUNTIME_POLICY_VERSION
from clip_factory.features.imports import transfer_audio
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.processing import audio_energy
from clip_factory.features.providers import RecordedMedia, ResolvedMedia
from clip_factory.features.scans import (
    CandidateWindow,
    RecordingScanner,
    ScanPolicy,
    ScanRequest,
    ScanService,
    ScanStore,
    merge_proposals,
    preview_url,
)
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

RECORDING_URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"
TWITCH_URL = "https://www.twitch.tv/videos/123456789"
SAMPLE_RATE = 16000
QUIET_AMPLITUDE = 0.005
LOUD_AMPLITUDE = 0.6
TONE_HZ = 440
THIRTY_MINUTES_MS = 30 * 60 * 1000
CHUNK_MS = 300_000
TEST_TOKEN = "scan-owner-token-" + "x" * 32
# Seconds into the recording: one burst early, one straddling the 300 s chunk boundary, one late.
BURSTS = ((180, 183, LOUD_AMPLITUDE), (298, 303, LOUD_AMPLITUDE), (1500, 1503, 0.3))


def proposal(at_ms: int, strength: float = 10.0) -> SignalProposal:
    return SignalProposal(
        at_ms=at_ms,
        start_ms=max(0, at_ms - 20_000),
        end_ms=at_ms + 25_000,
        kind="audio",
        strength=strength,
    )


class MergeTests(unittest.TestCase):
    def test_overlapping_proposals_extend_one_window_and_keep_strongest_anchor(self) -> None:
        open_window, touched, _ = merge_proposals(
            None, [proposal(60_000), proposal(61_000, 15.0), proposal(62_000)], 600_000
        )
        assert open_window is not None
        self.assertEqual(len(touched), 1)
        self.assertEqual((open_window.start_ms, open_window.end_ms), (40_000, 86_000))
        self.assertEqual((open_window.anchor_ms, open_window.signals), (61_000, 3))

    def test_continuous_signals_yield_focused_non_overlapping_windows(self) -> None:
        proposals = [proposal(at_ms) for at_ms in range(60_000, 200_000, 1000)]
        _, touched, _ = merge_proposals(None, proposals, 600_000)
        self.assertGreater(len(touched), 2)
        for earlier, later in itertools.pairwise(touched):
            self.assertLessEqual(earlier.end_ms, later.start_ms)
        for window in touched:
            self.assertLessEqual(window.end_ms - window.start_ms, 45_000)
            self.assertTrue(window.start_ms <= window.anchor_ms <= window.end_ms)

    def test_window_is_clamped_to_recording_end(self) -> None:
        open_window, _, _ = merge_proposals(None, [proposal(590_000)], 600_000)
        assert open_window is not None
        self.assertEqual(open_window.end_ms, 600_000)

    def test_existing_open_window_is_extended_across_calls(self) -> None:
        existing = CandidateWindow(280_000, 325_000, 300_000, 10.0, 1, id=7)
        open_window, touched, _ = merge_proposals(existing, [proposal(301_000)], 600_000)
        self.assertIs(open_window, existing)
        self.assertEqual([window.id for window in touched], [7])

    def test_rising_peaks_keep_window_within_one_source_window(self) -> None:
        rising = [
            proposal(at_ms, 10.0 + index)
            for index, at_ms in enumerate(range(20_000, 200_000, 25_000))
        ]
        open_window, touched, _ = merge_proposals(None, rising, 600_000)
        assert open_window is not None
        self.assertEqual(len(touched), 1)
        self.assertLessEqual(open_window.end_ms - open_window.start_ms, SOURCE_WINDOW_MAX_MS)
        self.assertTrue(open_window.start_ms <= open_window.anchor_ms <= open_window.end_ms)

    def test_floor_prevents_overlap_after_open_window_is_dropped(self) -> None:
        open_window, _, floor_ms = merge_proposals(None, [proposal(60_000)], 600_000, 45_000)
        assert open_window is not None
        self.assertEqual(open_window.start_ms, 45_000)
        self.assertEqual(floor_ms, open_window.end_ms)

    def test_preview_links_open_the_window_start(self) -> None:
        self.assertEqual(preview_url(RECORDING_URL, 3_725_400), RECORDING_URL + "&t=3725s")
        self.assertEqual(preview_url(TWITCH_URL, 3_725_400), TWITCH_URL + "?t=1h2m5s")

    def test_scan_request_canonicalizes_links(self) -> None:
        request = ScanRequest(url="https://youtu.be/iatsOnNoLiI", model="gpt-test")
        self.assertEqual(request.url, RECORDING_URL)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
class AudioExcerptTests(unittest.TestCase):
    def test_audio_excerpt_retrieves_only_the_requested_range(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "recording.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-nostdin",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=5:duration=12",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=12",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-c:a",
                    "aac",
                    "-shortest",
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            excerpt = Path(root) / "excerpt.wav"
            transfer_audio(str(source), 4000, 5000, excerpt, 1024 * 1024, protocols="file")

            with wave.open(str(excerpt)) as audio:
                self.assertEqual((audio.getnchannels(), audio.getframerate()), (1, SAMPLE_RATE))
                self.assertAlmostEqual(audio.getnframes() / SAMPLE_RATE, 5.0, delta=0.1)
            self.assertEqual(len(audio_energy(excerpt, Path(root))), 5)


class SyntheticRecording:
    """Resolver and audio fetcher for a long recording with known loud moments."""

    def __init__(
        self, duration_ms: int = THIRTY_MINUTES_MS, bursts: tuple[Any, ...] = BURSTS
    ) -> None:
        self.duration_ms = duration_ms
        self.bursts = bursts
        self.fetched: list[int] = []
        self.failing: set[int] = set()
        self.resolutions = 0
        self.title: str | None = None

    def resolve(self, url: str) -> RecordedMedia:
        self.resolutions += 1
        media = ResolvedMedia("iatsOnNoLiI", url, "https://media.example/video")
        return RecordedMedia(media, "Synthetic Creator", self.duration_ms, title=self.title)

    def fetch(
        self, url: str, start_ms: int, duration_ms: int, destination: Path, byte_limit: int
    ) -> None:
        self.fetched.append(start_ms)
        if start_ms in self.failing:
            raise RuntimeError("Could not retrieve the requested recording window")
        times = start_ms / 1000 + np.arange(duration_ms * SAMPLE_RATE // 1000) / SAMPLE_RATE
        amplitude = np.full(times.shape, QUIET_AMPLITUDE)
        for start_s, end_s, loud in self.bursts:
            amplitude[(times >= start_s) & (times < end_s)] = loud
        samples = (amplitude * np.sin(2 * np.pi * TONE_HZ * times) * 32767).astype(np.int16)
        with wave.open(str(destination), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(SAMPLE_RATE)
            output.writeframes(samples.tobytes())


@requires_postgres
@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required for audio energy")
class RecordingScanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("scan_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "TRUNCATE recording_scans,scan_candidates,streams,account_state,events,"
                "streamer_profiles RESTART IDENTITY CASCADE"
            )
            connection.execute("INSERT INTO account_state(id) VALUES(1)")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.scratch = Path(temporary.name)
        self.store = ScanStore(self.db)
        self.queue = JobQueue(self.db)
        self.recording = SyntheticRecording()

    def service(self, max_candidates: int = 20, queue: JobQueue | None = None) -> ScanService:
        return ScanService(
            self.store,
            queue or self.queue,
            max_candidates=lambda: max_candidates,
            detector_id=DEFAULT_DETECTOR_ID,
            ranker_id=DEFAULT_RANKER_ID,
            editorial_runtime=lambda: RUNTIME_POLICY_VERSION,
        )

    def scanner(self, **policy: Any) -> RecordingScanner:
        return RecordingScanner(
            self.store,
            self.scratch,
            ScanPolicy(chunk_ms=CHUNK_MS, **policy),
            resolver=self.recording.resolve,
            fetcher=self.recording.fetch,
        )

    def start_scan(self, max_candidates: int = 20, key: str = "scan-1") -> dict[str, Any]:
        self.service(max_candidates).create(ScanRequest(url=RECORDING_URL, model="gpt-test"), key)
        scan = self.store.claim("scanner", 1, 600)
        assert scan is not None
        return scan

    def scan_all(self, max_candidates: int = 20) -> dict[str, Any]:
        scan = self.start_scan(max_candidates)
        self.scanner().run(scan)
        result = self.service(max_candidates).get(scan["id"])
        assert result is not None
        return result

    def count(self, table: str) -> int:
        with self.db.connection() as connection:
            row = connection.execute(f"SELECT count(*) AS count FROM {table}").fetchone()
        assert row is not None
        return int(row["count"])

    def test_the_stream_title_names_a_recording_until_the_owner_or_the_editor_does(self) -> None:
        self.recording.title = "Day 3 of the GTA RP marathon"
        scan = self.scan_all()
        self.assertEqual(
            (scan["name"], scan["name_origin"]), ("Day 3 of the GTA RP marathon", "stream")
        )
        self.assertTrue(self.store.name_by_editor(scan["id"], "The heist goes wrong on day 3"))
        self.store.rename(scan["id"], "My own name")
        # The editor never replaces a name the owner typed.
        self.assertFalse(self.store.name_by_editor(scan["id"], "Another name"))
        named = self.store.get(scan["id"])
        assert named is not None
        self.assertEqual((named["name"], named["name_origin"]), ("My own name", "owner"))

    def test_long_recording_finds_moments_beyond_opening_and_merges_chunk_boundary(self) -> None:
        scan = self.scan_all()

        self.assertEqual(scan["state"], "ready")
        self.assertEqual(scan["coverage"], [[0, THIRTY_MINUTES_MS]])
        self.assertEqual(scan["gaps"], [])
        anchors = [candidate["anchor_ms"] for candidate in scan["candidates"]]
        self.assertEqual(len(anchors), 3)
        self.assertTrue(all(anchor > 120_000 for anchor in anchors))
        boundary = [c for c in scan["candidates"] if c["start_ms"] <= CHUNK_MS <= c["end_ms"]]
        self.assertEqual(len(boundary), 1)
        self.assertEqual(boundary[0]["evidence"]["kind"], "fused")
        self.assertTrue(boundary[0]["preview_url"].startswith(RECORDING_URL + "&t="))
        self.assertEqual(self.count("runs"), 0)
        self.assertEqual(self.count("invocations"), 0)
        with self.db.connection() as connection:
            events = connection.execute(
                "SELECT kind,data FROM events WHERE kind LIKE 'scan_%' ORDER BY id"
            ).fetchall()
        self.assertEqual([event["kind"] for event in events], ["scan_created", "scan_finished"])
        self.assertEqual(events[1]["data"]["moments"], 3)
        self.assertEqual(events[1]["data"]["state"], "ready")

    def test_restart_resumes_after_last_recorded_chunk(self) -> None:
        scan = self.start_scan()
        self.assertEqual(self.scanner().run(scan, max_chunks=2), "paused")
        with self.db.connection() as connection:
            connection.execute("UPDATE recording_scans SET lease_until=now()-interval '1 second'")
        resumed = self.store.claim("replacement", 1, 600)
        assert resumed is not None
        self.recording.fetched.clear()

        self.assertEqual(self.scanner().run(resumed), "ready")
        self.assertEqual(self.recording.fetched[0], 2 * CHUNK_MS)
        result = self.store.get(scan["id"])
        assert result is not None
        self.assertEqual(len(result["candidates"]), 3)
        self.assertEqual(result["coverage"], [[0, THIRTY_MINUTES_MS]])

    def test_unavailable_chunks_are_reported_as_partial_coverage(self) -> None:
        self.recording.failing = {2 * CHUNK_MS}
        scan = self.scan_all()

        self.assertEqual(scan["state"], "partial")
        self.assertEqual(
            scan["gaps"],
            [{"start_ms": 2 * CHUNK_MS, "end_ms": 3 * CHUNK_MS, "reason": "media_unavailable"}],
        )
        self.assertEqual(scan["coverage"], [[0, 2 * CHUNK_MS], [3 * CHUNK_MS, THIRTY_MINUTES_MS]])
        self.assertEqual(len(scan["candidates"]), 3)
        # The failed chunk re-resolved the media URL once before giving up.
        self.assertEqual(self.recording.fetched.count(2 * CHUNK_MS), 2)

    def test_repeated_failures_without_coverage_fail_the_scan(self) -> None:
        self.recording.failing = {start for start in range(0, THIRTY_MINUTES_MS, CHUNK_MS)}
        scan = self.scan_all()

        self.assertEqual((scan["state"], scan["reason"]), ("failed", "media_unavailable"))
        self.assertEqual(scan["candidates"], [])

    def test_unavailable_recording_fails_without_coverage(self) -> None:
        scan = self.start_scan()

        def unavailable(url: str) -> RecordedMedia:
            raise ValueError("The recording must be available for playback")

        self.recording.resolve = unavailable  # type: ignore[method-assign]
        self.assertEqual(self.scanner().run(scan), "failed")
        result = self.store.get(scan["id"])
        assert result is not None
        self.assertEqual(result["reason"], "recording_unavailable")

    def test_resolver_failure_on_resume_keeps_partial_coverage(self) -> None:
        scan = self.start_scan()
        self.scanner().run(scan, max_chunks=2)
        with self.db.connection() as connection:
            connection.execute("UPDATE recording_scans SET lease_until=now()-interval '1 second'")
        resumed = self.store.claim("replacement", 1, 600)
        assert resumed is not None

        def unavailable(url: str) -> RecordedMedia:
            raise ValueError("Recording duration is unavailable")

        self.recording.resolve = unavailable  # type: ignore[method-assign]
        self.assertEqual(self.scanner().run(resumed), "partial")
        result = self.store.get(scan["id"])
        assert result is not None
        self.assertEqual(result["reason"], "recording_unavailable")
        self.assertEqual(len(result["candidates"]), 2)

    def test_picked_open_window_is_frozen_and_later_signals_start_new_candidates(self) -> None:
        scan = self.start_scan()
        self.scanner().run(scan, max_chunks=1)
        first = self.store.get(scan["id"])
        assert first is not None
        picked = next(c for c in first["candidates"] if c["id"] == first["open_candidate_id"])
        self.service().pick(scan["id"], [picked["id"]])

        self.scanner().run(first)
        result = self.store.get(scan["id"])
        assert result is not None
        frozen = next(c for c in result["candidates"] if c["id"] == picked["id"])
        self.assertEqual(
            (frozen["start_ms"], frozen["end_ms"]), (picked["start_ms"], picked["end_ms"])
        )
        windows = sorted((c["start_ms"], c["end_ms"]) for c in result["candidates"])
        for (_, earlier_end), (later_start, _) in itertools.pairwise(windows):
            self.assertLessEqual(earlier_end, later_start)

    def test_quiet_recording_has_no_candidates(self) -> None:
        self.recording = SyntheticRecording(duration_ms=CHUNK_MS, bursts=())
        scan = self.scan_all()
        self.assertEqual((scan["state"], scan["candidates"]), ("no_candidates", []))

    def test_recording_beyond_scan_limit_is_partial(self) -> None:
        scan = self.start_scan()
        self.assertEqual(self.scanner(max_recording_ms=2 * CHUNK_MS).run(scan), "partial")
        result = self.store.get(scan["id"])
        assert result is not None
        self.assertEqual(result["reason"], "recording_length_limit")
        self.assertEqual(result["coverage"], [[0, 2 * CHUNK_MS]])

    def test_candidate_cap_keeps_strongest_moments(self) -> None:
        scan = self.scan_all(max_candidates=2)

        self.assertEqual(len(scan["candidates"]), 2)
        self.assertEqual(scan["suppressed_candidates"], 1)
        self.assertTrue(all(c["anchor_ms"] < 1_500_000 for c in scan["candidates"]))

    def test_rescan_resumes_stored_audio_and_ranks_without_fetching_again(self) -> None:
        scan = self.start_scan()
        self.scanner().run(scan, max_chunks=2)
        self.store.cancel(scan["id"])

        restarted = self.service().rescan(scan["id"], "auto")
        self.assertEqual(
            (restarted["state"], restarted["scanned_through_ms"]), ("queued", 2 * CHUNK_MS)
        )
        claimed = self.store.claim("scanner", 1, 600)
        assert claimed is not None
        self.recording.fetched.clear()
        self.assertEqual(self.scanner().run(claimed), "ready")
        self.assertEqual(self.recording.fetched[0], 2 * CHUNK_MS)
        result = self.store.get(scan["id"])
        assert result is not None
        self.assertEqual(result["coverage"], [[0, THIRTY_MINUTES_MS]])
        self.assertIsNotNone(result["signals"])
        self.assertTrue(all(c["score"] is not None for c in result["candidates"]))

    def test_full_rescan_keeps_picks_and_never_overlaps_them(self) -> None:
        scan = self.scan_all()
        picked = scan["candidates"][0]
        self.service().pick(scan["id"], [picked["id"]])

        restarted = self.service().rescan(scan["id"], "full")
        self.assertEqual((restarted["coverage"], restarted["scanned_through_ms"]), ([], 0))
        claimed = self.store.claim("scanner", 1, 600)
        assert claimed is not None
        self.assertEqual(self.scanner().run(claimed), "ready")
        result = self.store.get(scan["id"])
        assert result is not None
        kept = next(c for c in result["candidates"] if c["id"] == picked["id"])
        self.assertEqual((kept["start_ms"], kept["end_ms"]), (picked["start_ms"], picked["end_ms"]))
        windows = sorted((c["start_ms"], c["end_ms"]) for c in result["candidates"])
        for (_, earlier_end), (later_start, _) in itertools.pairwise(windows):
            self.assertLessEqual(earlier_end, later_start)
        with self.db.connection() as connection:
            kinds = [
                row["kind"]
                for row in connection.execute(
                    "SELECT kind FROM events WHERE kind LIKE 'scan_%' ORDER BY id"
                ).fetchall()
            ]
        self.assertIn("scan_restarted", kinds)

    def test_rescan_retires_picks_that_made_nothing_and_keeps_live_ones(self) -> None:
        scan = self.scan_all()
        skipped, deleted, producing = (c["id"] for c in scan["candidates"][:3])
        results = self.service().pick(scan["id"], [skipped, deleted, producing])
        runs = {result["candidate_id"]: result["run_id"] for result in results}
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE runs SET state='succeeded',disposition='reject' WHERE id=%s",
                (runs[skipped],),
            )
            connection.execute(
                "UPDATE runs SET state='cancelled',deleted_at=now(),clip_deleted_at=now() WHERE id=%s",
                (runs[deleted],),
            )

        restarted = self.service().rescan(scan["id"], "auto")
        self.assertEqual(restarted["state"], "queued")
        claimed = self.store.claim("scanner", 1, 600)
        assert claimed is not None
        self.scanner().run(claimed)
        result = self.store.get(scan["id"])
        assert result is not None
        listed = {c["id"] for c in result["candidates"]}
        self.assertIn(producing, listed)
        self.assertFalse({skipped, deleted} & listed)
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT id,state,run_id FROM scan_candidates WHERE id=ANY(%s)",
                ([skipped, deleted],),
            ).fetchall()
        self.assertEqual({row["state"] for row in rows}, {"retired"})
        self.assertEqual({row["run_id"] for row in rows}, {runs[skipped], runs[deleted]})

    def test_running_scan_cannot_be_rescanned(self) -> None:
        scan = self.start_scan()
        with self.assertRaises(ValueError):
            self.service().rescan(scan["id"], "auto")

    def test_cancelled_scan_stops_and_keeps_found_candidates(self) -> None:
        scan = self.start_scan()
        self.scanner().run(scan, max_chunks=2)
        self.store.cancel(scan["id"])

        self.assertEqual(self.scanner().run(scan), "lease_lost")
        result = self.store.get(scan["id"])
        assert result is not None
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(len(result["candidates"]), 2)

    def test_picks_queue_one_run_each_and_repeats_return_the_same_run(self) -> None:
        scan = self.scan_all()
        service = self.service()
        first, second, third = (candidate["id"] for candidate in scan["candidates"])

        picked = service.pick(scan["id"], [first, second])
        self.assertEqual([result["status"] for result in picked], ["queued", "queued"])
        repeated = service.pick(scan["id"], [first, second])
        self.assertEqual([result["status"] for result in repeated], ["existing", "existing"])
        self.assertEqual(
            [result["run_id"] for result in repeated], [result["run_id"] for result in picked]
        )
        self.assertEqual(self.count("runs"), 2)

        later = service.pick(scan["id"], [third])
        self.assertEqual(later[0]["status"], "queued")
        self.assertEqual(self.count("runs"), 3)
        for result in [*picked, *later]:
            run = self.queue.get_run(result["run_id"])
            assert run is not None
            self.assertEqual(run["source_metadata"]["origin"]["scan_id"], scan["id"])
            self.assertEqual(run["source_metadata"]["video_link"]["url"], RECORDING_URL)
            # The scan was made with no quality chosen, so its clips fetch at the 1080p setting.
            self.assertEqual(run["source_metadata"]["video_link"]["max_height"], 1080)
        self.assertEqual(self.count("invocations"), 0)

    def test_a_scan_keeps_its_chosen_quality_or_takes_the_setting(self) -> None:
        service = self.service()
        service.source_quality = lambda: 1440
        chosen = service.create(
            ScanRequest(url=RECORDING_URL, model="gpt-test", quality=2160), "q-1"
        )
        default = service.create(ScanRequest(url=RECORDING_URL, model="gpt-test"), "q-2")
        self.assertEqual((chosen["source_quality"], default["source_quality"]), (2160, 1440))

    def test_picks_follow_the_settings_editor_once_it_moved_to_another_source(self) -> None:
        scan = self.scan_all()
        first, second = (candidate["id"] for candidate in scan["candidates"][:2])
        same = self.service()
        same.default_model = lambda: "gpt-other"
        kept = same.pick(scan["id"], [first])[0]
        moved = ScanService(
            self.store,
            self.queue,
            max_candidates=lambda: 20,
            detector_id=DEFAULT_DETECTOR_ID,
            ranker_id=DEFAULT_RANKER_ID,
            editorial_runtime=lambda: CLAUDE_RUNTIME,
            default_model=lambda: "claude-sonnet-5-5",
        ).pick(scan["id"], [second])[0]
        kept_run = self.queue.get_run(kept["run_id"])
        moved_run = self.queue.get_run(moved["run_id"])
        assert kept_run is not None and moved_run is not None
        # Scanned with a Codex model: kept while Settings is still on Codex, Claude once Settings moved there.
        self.assertEqual(kept_run["snapshot"]["model"], "gpt-test")
        self.assertEqual(moved_run["snapshot"]["model"], "claude-sonnet-5-5")
        self.assertEqual(moved_run["snapshot"]["editorial_runtime"], CLAUDE_RUNTIME)

    def test_concurrent_picks_of_one_candidate_share_a_run(self) -> None:
        scan = self.scan_all()
        candidate_id = scan["candidates"][0]["id"]
        service = self.service()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: service.pick(scan["id"], [candidate_id]), range(4)))

        self.assertEqual(len({result[0]["run_id"] for result in results}), 1)
        self.assertEqual(self.count("runs"), 1)

    def test_picks_beyond_queue_capacity_wait_and_are_admitted_later(self) -> None:
        scan = self.scan_all()
        crowded = JobQueue(self.db, QueuePolicy(max_stream_backlog=1))
        service = self.service(queue=crowded)
        first, second = (candidate["id"] for candidate in scan["candidates"][:2])

        results = service.pick(scan["id"], [first, second])
        self.assertEqual([result["status"] for result in results], ["queued", "waiting"])
        self.assertEqual(results[1]["reason"], "queue_capacity")
        self.assertEqual(
            service.admit_waiting(),
            [{"candidate_id": second, "status": "waiting", "reason": "queue_capacity"}],
        )

        crowded.cancel(results[0]["run_id"])
        admitted = service.admit_waiting()
        self.assertEqual(admitted[0]["status"], "queued")
        self.assertEqual(self.count("runs"), 2)

    def test_failed_production_stays_tied_to_the_picked_moment(self) -> None:
        scan = self.scan_all()
        candidate_id = scan["candidates"][0]["id"]
        service = self.service()
        run_id = service.pick(scan["id"], [candidate_id])[0]["run_id"]
        self.queue.cancel(run_id)

        result = service.get(scan["id"])
        assert result is not None
        candidate = next(c for c in result["candidates"] if c["id"] == candidate_id)
        self.assertEqual(candidate["run_id"], run_id)
        self.assertEqual(candidate["run"]["state"], "cancelled")

    def test_picked_moment_reports_its_deleted_job(self) -> None:
        scan = self.scan_all()
        candidate_id = scan["candidates"][0]["id"]
        service = self.service()
        run_id = service.pick(scan["id"], [candidate_id])[0]["run_id"]
        self.queue.cancel(run_id)
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE runs SET deleted_at=now(),clip_deleted_at=now() WHERE id=%s", (run_id,)
            )

        result = service.get(scan["id"])
        assert result is not None
        candidate = next(c for c in result["candidates"] if c["id"] == candidate_id)
        self.assertEqual(candidate["run_id"], run_id)
        self.assertIsNotNone(candidate["run"]["deleted_at"])
        self.assertIsNone(self.queue.get_run(run_id))

    def test_picked_moment_shows_why_the_editor_skipped_it(self) -> None:
        scan = self.scan_all()
        candidate_id = scan["candidates"][0]["id"]
        service = self.service()
        run_id = service.pick(scan["id"], [candidate_id])[0]["run_id"]
        decision = {
            "disposition": "reject",
            "reason": "Routine map navigation with no payoff.",
            "concerns": ["No clear reaction"],
        }
        with self.queue.db.connection() as connection:
            connection.execute(
                "UPDATE runs SET state='succeeded',disposition='reject',"
                "context=context||jsonb_build_object('decision',%s::jsonb) WHERE id=%s",
                (json.dumps(decision), run_id),
            )

        verdict = {
            "stage": "select",
            "outcome": "reject",
            "reason": "Routine map navigation with no payoff.",
            "concerns": ["No clear reaction"],
        }
        result = service.get(scan["id"])
        assert result is not None
        candidate = next(c for c in result["candidates"] if c["id"] == candidate_id)
        self.assertEqual(candidate["run"]["editorial"], verdict)
        run = self.queue.get_run(run_id)
        assert run is not None
        self.assertEqual(run["editorial"], verdict)

    def test_rejected_submission_returns_the_pick_for_retry(self) -> None:
        scan = self.scan_all()
        candidate = scan["candidates"][0]
        # Occupy the candidate's idempotency key with a different command.
        self.queue.submit(
            "other-source",
            {},
            {"model": "other"},
            "other-stream",
            f"scan:{scan['id']}:{candidate['id']}",
        )

        results = self.service().pick(scan["id"], [candidate["id"]])
        self.assertEqual(
            results[0],
            {"candidate_id": candidate["id"], "status": "failed", "reason": "submission_rejected"},
        )
        result = self.store.get(scan["id"])
        assert result is not None
        returned = next(c for c in result["candidates"] if c["id"] == candidate["id"])
        self.assertEqual(
            (returned["state"], returned["reason"]), ("available", "submission_rejected")
        )
        self.assertEqual(self.service().admit_waiting(), [])

    def test_unknown_candidates_are_reported_per_pick(self) -> None:
        scan = self.scan_all()
        results = self.service().pick(scan["id"], [999_999])
        self.assertEqual(results, [{"candidate_id": 999_999, "status": "unknown"}])


@requires_postgres
class ScanApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("scan_api_test")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        settings = ServiceSettings(
            database_url=self.isolated.dsn,
            api_token=TEST_TOKEN,
            artifact_root=root / "artifacts",
            work_root=root / "work",
        )
        self.client = TestClient(create_app(settings, self.isolated.db))
        self.client.__enter__()
        self.headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self.isolated.close()

    def test_scan_submission_is_idempotent_and_queues_no_production(self) -> None:
        body = {"url": "https://youtu.be/iatsOnNoLiI", "model": "gpt-test"}
        headers = {**self.headers, "Idempotency-Key": "scan-key"}
        first = self.client.post("/v1/scans", json=body, headers=headers)
        second = self.client.post("/v1/scans", json=body, headers=headers)

        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(first.json()["state"], "queued")
        self.assertNotIn("lease_token", first.json())
        scan = self.client.get(f"/v1/scans/{first.json()['id']}", headers=self.headers).json()
        self.assertEqual(scan["candidates"], [])
        self.assertEqual(self.client.get("/v1/jobs", headers=self.headers).json(), [])

    def test_conflicting_key_and_invalid_links_are_rejected(self) -> None:
        headers = {**self.headers, "Idempotency-Key": "scan-key"}
        self.client.post(
            "/v1/scans", json={"url": RECORDING_URL, "model": "gpt-test"}, headers=headers
        )
        conflict = self.client.post(
            "/v1/scans", json={"url": TWITCH_URL, "model": "gpt-test"}, headers=headers
        )
        invalid = self.client.post(
            "/v1/scans", json={"url": "https://example.com/v", "model": "gpt-test"}, headers=headers
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(invalid.status_code, 422)

    def test_recordings_can_be_named_renamed_and_cleared(self) -> None:
        headers = {**self.headers, "Idempotency-Key": "named-scan"}
        created = self.client.post(
            "/v1/scans",
            json={"url": RECORDING_URL, "model": "gpt-test", "name": "  Kai Cenat Live  "},
            headers=headers,
        ).json()
        self.assertEqual(created["name"], "Kai Cenat Live")
        listed = self.client.get("/v1/scans", headers=self.headers).json()
        self.assertEqual(listed[0]["name"], "Kai Cenat Live")

        path = f"/v1/scans/{created['id']}/name"
        renamed = self.client.post(path, json={"name": "Rodeo night"}, headers=self.headers)
        self.assertEqual(renamed.json()["name"], "Rodeo night")
        cleared = self.client.post(path, json={"name": "   "}, headers=self.headers)
        self.assertIsNone(cleared.json()["name"])
        too_long = self.client.post(path, json={"name": "x" * 121}, headers=self.headers)
        self.assertEqual(too_long.status_code, 422)
        missing = self.client.post(
            "/v1/scans/missing/name", json={"name": "x"}, headers=self.headers
        )
        self.assertEqual(missing.status_code, 404)

    def test_picks_report_each_candidate_and_cancel_is_idempotent(self) -> None:
        headers = {**self.headers, "Idempotency-Key": "scan-key"}
        scan_id = self.client.post(
            "/v1/scans", json={"url": RECORDING_URL, "model": "gpt-test"}, headers=headers
        ).json()["id"]

        picks = self.client.post(
            f"/v1/scans/{scan_id}/picks", json={"candidate_ids": [1]}, headers=self.headers
        )
        self.assertEqual(picks.json(), {"results": [{"candidate_id": 1, "status": "unknown"}]})
        for _ in range(2):
            cancelled = self.client.post(f"/v1/scans/{scan_id}/cancel", headers=self.headers)
            self.assertEqual(cancelled.json()["state"], "cancelled")
        missing = self.client.post(
            "/v1/scans/missing/picks", json={"candidate_ids": [1]}, headers=self.headers
        )
        self.assertEqual(missing.status_code, 404)

    def test_picks_keep_the_model_selected_when_the_scan_started(self) -> None:
        model = "claude-haiku-5-5"
        # The scan's model is kept while Settings runs the editor on the same source.
        chosen = self.client.post(
            "/v1/settings", json={"default_model": "claude-sonnet-5-5"}, headers=self.headers
        )
        self.assertEqual(chosen.status_code, 200, chosen.text)
        created = self.client.post(
            "/v1/scans",
            json={"url": RECORDING_URL, "model": model},
            headers={**self.headers, "Idempotency-Key": "claude-scan"},
        )
        self.assertEqual(created.status_code, 202)
        scan_id = created.json()["id"]
        with self.isolated.db.connection() as connection:
            candidate = connection.execute(
                "INSERT INTO scan_candidates (scan_id,start_ms,end_ms,anchor_ms,strength,evidence,preview_url) "
                "VALUES (%s,0,1000,500,1,'{}',%s) RETURNING id",
                (scan_id, RECORDING_URL),
            ).fetchone()
        assert candidate is not None
        picked = self.client.post(
            f"/v1/scans/{scan_id}/picks",
            json={"candidate_ids": [candidate["id"]]},
            headers=self.headers,
        )
        self.assertEqual(picked.status_code, 200, picked.text)
        run_id = picked.json()["results"][0]["run_id"]
        with self.isolated.db.connection() as connection:
            run = connection.execute(
                "SELECT snapshot,editorial_provider FROM runs WHERE id=%s",
                (run_id,),
            ).fetchone()
        assert run is not None
        self.assertEqual(run["snapshot"]["model"], model)
        self.assertEqual(run["snapshot"]["editorial_runtime"], CLAUDE_RUNTIME)
        self.assertEqual(run["editorial_provider"], "claude")

    def test_rescan_changes_the_model_only_for_new_picks(self) -> None:
        original_model = "gpt-test"
        next_model = "claude-sonnet-5-5"
        creation_headers = {**self.headers, "Idempotency-Key": "change-model-scan"}
        created = self.client.post(
            "/v1/scans",
            json={"url": RECORDING_URL, "model": original_model},
            headers=creation_headers,
        )
        self.assertEqual(created.status_code, 202)
        scan_id = created.json()["id"]
        scan_path = f"/v1/scans/{scan_id}"

        def seed_moments(*starts: int) -> list[int]:
            with self.isolated.db.connection() as connection:
                rows = connection.execute(
                    "INSERT INTO scan_candidates (scan_id,start_ms,end_ms,anchor_ms,strength,evidence,preview_url) "
                    "SELECT %s,start_ms,start_ms+1000,start_ms+500,1,'{}',%s "
                    "FROM unnest(%s::bigint[]) AS moments(start_ms) RETURNING id",
                    (scan_id, RECORDING_URL, list(starts)),
                ).fetchall()
            return [row["id"] for row in rows]

        first, waiting = seed_moments(0, 40000)
        picked = self.client.post(
            f"{scan_path}/picks",
            json={"candidate_ids": [first]},
            headers=self.headers,
        )
        self.assertEqual(picked.status_code, 200, picked.text)
        previous_run = picked.json()["results"][0]["run_id"]
        store = ScanStore(self.isolated.db)
        store.request_picks(scan_id, [waiting])
        self.assertEqual(
            self.client.post(f"{scan_path}/cancel", headers=self.headers).status_code, 200
        )
        rejected = self.client.post(
            f"{scan_path}/rescan",
            json={"model": "claude-unsupported"},
            headers=self.headers,
        )
        self.assertEqual(rejected.status_code, 409)

        restarted = self.client.post(
            f"{scan_path}/rescan",
            json={"model": next_model},
            headers=self.headers,
        )
        self.assertEqual(restarted.status_code, 202, restarted.text)
        self.assertEqual(restarted.json()["model"], next_model)
        replay = self.client.post(
            "/v1/scans",
            json={"url": RECORDING_URL, "model": original_model},
            headers=creation_headers,
        )
        self.assertEqual(replay.status_code, 202, replay.text)
        self.assertEqual(replay.json()["id"], scan_id)
        conflict = self.client.post(
            "/v1/scans",
            json={"url": RECORDING_URL, "model": next_model},
            headers=creation_headers,
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(
            [(row["id"], row["model"]) for row in store.waiting_picks(2)],
            [(waiting, original_model)],
        )
        (new,) = seed_moments(80000)
        result = self.client.post(
            f"{scan_path}/picks",
            json={"candidate_ids": [waiting, new]},
            headers=self.headers,
        )
        self.assertEqual(result.status_code, 200, result.text)
        waiting_run, new_run = [item["run_id"] for item in result.json()["results"]]
        with self.isolated.db.connection() as connection:
            runs = connection.execute(
                "SELECT id,snapshot,editorial_provider FROM runs WHERE id=ANY(%s)",
                ([previous_run, waiting_run, new_run],),
            ).fetchall()
        # Settings still runs the editor on Codex, so a pick from the Claude rescan follows Settings instead.
        self.assertEqual(
            {row["id"]: (row["snapshot"]["model"], row["editorial_provider"]) for row in runs},
            {
                previous_run: (original_model, "codex"),
                waiting_run: (original_model, "codex"),
                new_run: ("gpt-5.6-sol", "codex"),
            },
        )


if __name__ == "__main__":
    unittest.main()

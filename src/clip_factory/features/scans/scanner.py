import logging
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from clip_factory.features.detection import (
    LiveMomentDetector,
    LiveSignalState,
    RollingMomentDetector,
)
from clip_factory.features.imports import transfer_audio
from clip_factory.features.processing import pcm_energy
from clip_factory.features.providers import (
    ChatReplayFetcher,
    ProviderError,
    RecordedMedia,
    fetch_chat_replay,
    resolve_recording,
    resolve_twitch_channel,
    resolve_youtube_channel,
)
from clip_factory.features.streamers import channel_needs_avatar
from clip_factory.infrastructure.logging import log_event

from .contracts import MILLISECONDS_PER_SECOND, CandidateWindow, ScanLeaseLost, ScanPolicy
from .fusion import fuse_scan, gather_audience
from .merging import merge_proposals
from .store import ChunkOutcome, ScanStore

Row = dict[str, Any]
RecordingResolver = Callable[[str], RecordedMedia]
FETCH_ERRORS = (RuntimeError, OSError, ValueError, subprocess.SubprocessError, ProviderError)
SCAN_EPOCH = 0
logger = logging.getLogger(__name__)


class AudioFetcher(Protocol):
    def __call__(
        self, url: str, start_ms: int, duration_ms: int, destination: Path, byte_limit: int
    ) -> None: ...


def _audio_source(recording: RecordedMedia) -> str:
    return recording.media.audio_url or recording.media.video_url


class RecordingScanner:
    def __init__(
        self,
        store: ScanStore,
        scratch_root: Path,
        policy: ScanPolicy | None = None,
        *,
        resolver: RecordingResolver = resolve_recording,
        fetcher: AudioFetcher = transfer_audio,
        detector: LiveMomentDetector | None = None,
        chat_replay: ChatReplayFetcher = fetch_chat_replay,
    ) -> None:
        self.store = store
        self.scratch_root = scratch_root
        self.policy = policy or ScanPolicy()
        self.resolver = resolver
        self.fetcher = fetcher
        self.detector = detector or RollingMomentDetector(self.policy.detector)
        self.chat_replay = chat_replay

    def run(self, scan: Row, *, max_chunks: int | None = None) -> str:
        scan_id, token = scan["id"], scan["lease_token"]
        try:
            try:
                recording = self.resolver(scan["url"])
            except FETCH_ERRORS as error:
                reason = error.reason if isinstance(error, ProviderError) else type(error).__name__
                log_event(
                    logger,
                    logging.WARNING,
                    "scan.recording.unavailable",
                    scan=scan_id,
                    reason=reason,
                )
                # A resumed scan keeps what it already covered.
                state = "partial" if scan["coverage"] else "failed"
                self.store.finish(scan_id, token, state, "recording_unavailable")
                return state
            if scan["duration_ms"] is None:
                identity = recording.channel_identity
                if (
                    not scan["profile_assigned"]
                    and identity is not None
                    and identity.provider in {"youtube", "twitch"}
                    and channel_needs_avatar(self.store.db, identity)
                ):
                    self.store.renew(scan_id, token, self.policy.lease_seconds)
                    try:
                        identity = (
                            resolve_youtube_channel(identity)
                            if identity.provider == "youtube"
                            else resolve_twitch_channel(identity)
                        )
                    except ProviderError as error:
                        log_event(
                            logger, logging.INFO, "scan.avatar.skipped", scan=scan_id, reason=error
                        )
                scan_end_ms = min(recording.duration_ms, self.policy.max_recording_ms)
                self.store.describe(
                    scan_id,
                    token,
                    creator=recording.creator,
                    duration_ms=recording.duration_ms,
                    scan_end_ms=scan_end_ms,
                    identity=identity,
                    thumbnail=recording.thumbnail,
                    title=recording.title,
                )
                scan = {**scan, "duration_ms": recording.duration_ms, "scan_end_ms": scan_end_ms}
            return self._scan_chunks(scan, recording, max_chunks)
        except ScanLeaseLost:
            log_event(logger, logging.WARNING, "scan.lease.lost", scan=scan_id)
            return "lease_lost"

    def _scan_chunks(self, scan: Row, recording: RecordedMedia, max_chunks: int | None) -> str:
        scan_id, token = scan["id"], scan["lease_token"]
        duration_ms, scan_end_ms = scan["duration_ms"], scan["scan_end_ms"]
        position = scan["scanned_through_ms"]
        elapsed_ms = scan["scan_elapsed_ms"]
        failures = scan["consecutive_failures"]
        state = LiveSignalState.model_validate(scan["detector_state"])
        open_window = self.store.open_window(scan)
        floor_ms = scan["candidate_floor_ms"]
        chunks = 0

        while position < scan_end_ms:
            if max_chunks is not None and chunks >= max_chunks:
                return "paused"
            if elapsed_ms >= self.policy.max_scan_seconds * MILLISECONDS_PER_SECOND:
                return self._stop_early(scan, recording, position, "scan_time_limit")
            if failures >= self.policy.max_consecutive_failures:
                return self._stop_early(scan, recording, position, "media_unavailable")

            chunk_end = min(position + self.policy.chunk_ms, scan_end_ms)
            started = time.monotonic()
            levels, recording = self._chunk_levels(scan, recording, position, chunk_end)
            elapsed_ms += round((time.monotonic() - started) * MILLISECONDS_PER_SECOND)

            covered: tuple[int, int] | None = None
            covered_levels: tuple[int, list[float]] | None = None
            gap: tuple[int, int, str] | None = None
            touched: list[CandidateWindow] = []
            if levels is None:
                gap = (position, chunk_end, "media_unavailable")
            else:
                covered_end = min(chunk_end, position + len(levels) * MILLISECONDS_PER_SECOND)
                # Energy is measured per whole second, so a sub-second encoder shortfall
                # still covers the chunk.
                if chunk_end - covered_end <= MILLISECONDS_PER_SECOND:
                    covered_end = chunk_end
                if covered_end > position:
                    covered = (position, covered_end)
                    covered_levels = (position, levels)
                    open_window, touched, floor_ms = self._detect(
                        state, open_window, floor_ms, position, levels, duration_ms
                    )
                if covered_end < chunk_end:
                    gap = (covered_end, chunk_end, "audio_shorter_than_expected")
            failures = 0 if covered is not None else failures + 1

            open_window = self.store.record_chunk(
                scan_id,
                token,
                self.policy.lease_seconds,
                ChunkOutcome(
                    scanned_through_ms=chunk_end,
                    elapsed_ms=elapsed_ms,
                    detector_state=state.model_dump(mode="json"),
                    candidate_floor_ms=floor_ms,
                    covered=covered,
                    gap=gap,
                    open_window=open_window,
                    touched=tuple(touched),
                    levels=covered_levels,
                ),
            )
            position = chunk_end
            chunks += 1

        return self._complete(scan, recording)

    def _chunk_levels(
        self, scan: Row, recording: RecordedMedia, start_ms: int, end_ms: int
    ) -> tuple[list[float] | None, RecordedMedia]:
        # Media URLs expire during long scans, so one failure re-resolves before retrying.
        last_error: Exception | None = None
        for attempt in range(2):
            # Each attempt can take minutes, so the lease is renewed before it starts.
            self.store.renew(scan["id"], scan["lease_token"], self.policy.lease_seconds)
            if attempt:
                try:
                    recording = self.resolver(scan["url"])
                except FETCH_ERRORS as error:
                    log_event(
                        logger,
                        logging.WARNING,
                        "scan.recording.refresh_failed",
                        scan=scan["id"],
                        start_ms=start_ms,
                        reason=error,
                    )
                    return None, recording
            self.scratch_root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.scratch_root, prefix="scan-") as scratch:
                excerpt = Path(scratch) / "excerpt.wav"
                try:
                    self.fetcher(
                        _audio_source(recording),
                        start_ms,
                        end_ms - start_ms,
                        excerpt,
                        self.policy.chunk_byte_limit,
                    )
                    return pcm_energy(excerpt), recording
                except FETCH_ERRORS as error:
                    last_error = error
                    continue
        log_event(
            logger,
            logging.WARNING,
            "scan.chunk.unavailable",
            scan=scan["id"],
            start_ms=start_ms,
            end_ms=end_ms,
            reason=last_error or "unknown",
        )
        return None, recording

    def _detect(
        self,
        state: LiveSignalState,
        open_window: CandidateWindow | None,
        floor_ms: int,
        start_ms: int,
        levels: list[float],
        duration_ms: int,
    ) -> tuple[CandidateWindow | None, list[CandidateWindow], int]:
        # The detector accepts at most one source window of levels per call.
        batch = self.policy.detector.maximum_window_ms // MILLISECONDS_PER_SECOND
        touched: list[CandidateWindow] = []
        for offset in range(0, len(levels), batch):
            proposals = self.detector.consume_audio(
                state,
                SCAN_EPOCH,
                start_ms + offset * MILLISECONDS_PER_SECOND,
                levels[offset : offset + batch],
            )
            open_window, changed, floor_ms = merge_proposals(
                open_window, proposals, duration_ms, floor_ms
            )
            touched += [window for window in changed if all(window is not seen for seen in touched)]
        return open_window, touched, floor_ms

    def _fuse(self, scan: Row, recording: RecordedMedia) -> None:
        # The chat replay download can take minutes, so the lease is renewed before it starts.
        self.store.renew(scan["id"], scan["lease_token"], self.policy.lease_seconds)
        audience = gather_audience(
            scan["url"],
            recording,
            self.scratch_root,
            self.chat_replay,
            byte_limit=self.policy.chat_replay_byte_limit,
            timeout_seconds=self.policy.chat_replay_timeout_seconds,
            progress=lambda offset_ms: self.store.record_replay_progress(
                scan["id"], scan["lease_token"], offset_ms
            ),
        )
        self.store.apply_fusion(
            scan["id"],
            scan["lease_token"],
            lambda current, levels, keep: fuse_scan(
                level_rows=levels,
                coverage=current["coverage"],
                scan_end_ms=current["scan_end_ms"],
                audience=audience,
                keep=keep,
                max_candidates=current["max_candidates"],
                policy=self.policy.fusion,
            ),
        )

    def _stop_early(self, scan: Row, recording: RecordedMedia, position: int, reason: str) -> str:
        current = self.store.get(scan["id"])
        assert current is not None
        has_coverage = bool(current["coverage"])
        if has_coverage:
            self._fuse(scan, recording)
        state = "partial" if has_coverage else "failed"
        log_event(
            logger, logging.WARNING, "scan.stopped", scan=scan["id"], state=state, reason=reason
        )
        self.store.finish(scan["id"], scan["lease_token"], state, reason)
        return state

    def _complete(self, scan: Row, recording: RecordedMedia) -> str:
        current = self.store.get(scan["id"])
        assert current is not None
        if current["coverage"]:
            self._fuse(scan, recording)
            current = self.store.get(scan["id"])
            assert current is not None
        if current["gaps"] or current["scan_end_ms"] < current["duration_ms"]:
            # Gaps are listed individually, so the length limit is the reason worth naming.
            length_limited = current["scan_end_ms"] < current["duration_ms"]
            reason = "recording_length_limit" if length_limited else "coverage_gaps"
            state = "partial" if current["coverage"] else "failed"
        else:
            reason = None
            state = "ready" if current["candidates"] else "no_candidates"
        level = logging.INFO if state in {"ready", "no_candidates"} else logging.WARNING
        log_event(logger, level, "scan.finished", scan=scan["id"], state=state, reason=reason)
        self.store.finish(scan["id"], scan["lease_token"], state, reason)
        return state

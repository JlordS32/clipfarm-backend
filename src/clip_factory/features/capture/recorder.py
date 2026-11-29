import csv
import logging
import math
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from clip_factory.infrastructure.logging import log_event

from .contracts import (
    CaptureError,
    CapturePolicy,
    CapturePressure,
    ClosedSegment,
    MediaInputs,
    ProcessHandle,
    session_key,
)

logger = logging.getLogger(__name__)
SEGMENT_LIST_SIZE = 100
MAXIMUM_LIST_BYTES = 128 * 1024
INPUT_TIMEOUT_MICROSECONDS = 10_000_000
# Consecutive segments share a boundary; a larger jump is the source's timestamps leaping (Twitch splices ad breaks
# with their own clock), not time passing, so the timeline carries on from the previous segment instead.
TIMESTAMP_JUMP_TOLERANCE_MS = 1000


class FFmpegRecorder:
    def __init__(
        self,
        root: Path,
        session_id: str,
        epoch: int,
        inputs: MediaInputs,
        policy: CapturePolicy,
        timeline_start_ms: int = 0,
        anchor_utc: datetime | None = None,
        contain: Callable[[int], ProcessHandle] | None = None,
        *,
        executable: str = "ffmpeg",
        realtime: bool = False,
    ) -> None:
        if epoch < 0 or timeline_start_ms < 0:
            raise ValueError("Capture epoch and timeline offset cannot be negative")
        self.root = root.resolve()
        self.session_id = session_key(session_id)
        self.epoch = epoch
        self.inputs = inputs
        self.policy = policy
        self.timeline_start_ms = timeline_start_ms
        self.anchor_utc = anchor_utc or datetime.now(UTC)
        if self.anchor_utc.tzinfo is None:
            raise ValueError("Capture anchor must include timezone")
        session_directory = (self.root / self.session_id).resolve()
        self.directory = (session_directory / str(epoch)).resolve()
        if session_directory.parent != self.root or self.directory.parent != session_directory:
            raise ValueError("Recorder directory is outside managed capture storage")
        self.list_path = self.directory / "closed.csv"
        self.contain = contain
        self.executable = executable
        self.realtime = realtime
        self._process: subprocess.Popen[bytes] | None = None
        self._handle: ProcessHandle | None = None
        self._last_sequence = -1
        self._stopped = False
        self._source_end_ms: int | None = None
        self._jump_correction_ms = 0

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process is not None else None

    def _input(self, value: str | Path) -> list[str]:
        options = ["-re"] if self.realtime else []
        if isinstance(value, Path):
            return options + ["-protocol_whitelist", "file,pipe", "-i", str(value.resolve())]
        return options + [
            "-rw_timeout",
            str(INPUT_TIMEOUT_MICROSECONDS),
            "-protocol_whitelist",
            "http,https,tcp,tls,crypto",
            "-i",
            value,
        ]

    def start(self) -> None:
        if self._process is not None or self._stopped:
            raise CaptureError("A recorder epoch can only start once")
        self.directory.mkdir(parents=True, exist_ok=False)
        args = [self.executable, "-hide_banner", "-loglevel", "error", "-y"]
        args += self._input(self.inputs.video_url)
        if self.inputs.audio_url is not None:
            args += self._input(self.inputs.audio_url)
        args += [
            "-copyts",
            "-start_at_zero",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0" if self.inputs.audio_url else "0:a:0?",
        ]
        args += [
            "-c",
            "copy",
            "-f",
            "segment",
            "-segment_format",
            "matroska",
            "-segment_time",
            str(self.policy.segment_seconds),
            "-reset_timestamps",
            "1",
            "-segment_list_type",
            "csv",
            "-segment_list_size",
            str(SEGMENT_LIST_SIZE),
            "-segment_list",
            str(self.list_path),
            str(self.directory / "segment-%09d.mkv"),
        ]
        try:
            self._process = subprocess.Popen(
                args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            if self.contain is not None:
                self._handle = self.contain(self._process.pid)
        except (OSError, ValueError) as error:
            log_event(logger, logging.WARNING, "capture.recorder.failed", reason=error)
            self.stop()
            raise CaptureError("Native recorder could not start") from None

    def poll(self) -> list[ClosedSegment]:
        if self._process is None:
            return []
        oversized = any(
            path.stat().st_size > self.policy.max_segment_bytes
            for path in self.directory.glob("segment-*.mkv")
            if path.is_file()
        )
        total = sum(
            path.stat().st_size for path in self.directory.glob("segment-*.mkv") if path.is_file()
        )
        if oversized or total > self.policy.max_bytes:
            self._terminate()
            raise CapturePressure("Recorder byte budget is exhausted")
        if self._process.poll() not in {None, 0} and not self._stopped:
            raise CaptureError("Native recorder transport ended unexpectedly")
        return self._closed()

    def _closed(self) -> list[ClosedSegment]:
        if not self.list_path.is_file():
            return []
        if self.list_path.stat().st_size > MAXIMUM_LIST_BYTES:
            raise CaptureError("Recorder manifest exceeds its bounded size")
        try:
            contents = self.list_path.read_text(encoding="utf-8")
        except PermissionError:
            # Windows denies reads while FFmpeg holds the manifest open for a write; poll again later.
            return []
        except OSError:
            raise CaptureError("Closed segment manifest is invalid or unavailable") from None

        # FFmpeg may be mid-write; only newline-terminated rows describe closed segments.
        complete = contents[: contents.rfind("\n") + 1]
        try:
            rows = list(csv.reader(complete.splitlines()))
            result = []
            for row in rows:
                if len(row) != 3:
                    continue
                filename, start, end = row
                path = self.directory / Path(filename).name
                if not path.name.startswith("segment-") or path.suffix != ".mkv":
                    raise ValueError("Unexpected segment name")
                sequence = int(path.stem.removeprefix("segment-"))
                if sequence <= self._last_sequence:
                    continue
                start_seconds, end_seconds = float(start), float(end)
                if not math.isfinite(start_seconds) or not math.isfinite(end_seconds):
                    raise ValueError("Invalid media timestamp")
                source_start, source_end = round(start_seconds * 1000), round(end_seconds * 1000)
                if (
                    self._source_end_ms is not None
                    and abs(source_start - self._source_end_ms) > TIMESTAMP_JUMP_TOLERANCE_MS
                ):
                    self._jump_correction_ms += self._source_end_ms - source_start
                self._source_end_ms = source_end
                start_ms = source_start + self._jump_correction_ms
                end_ms = source_end + self._jump_correction_ms
                result.append(
                    ClosedSegment(
                        self.session_id,
                        self.epoch,
                        sequence,
                        self.timeline_start_ms + start_ms,
                        self.timeline_start_ms + end_ms,
                        path,
                        self.anchor_utc + timedelta(milliseconds=start_ms),
                        path.stat().st_size,
                    )
                )
            if result:
                self._last_sequence = result[-1].sequence
            return result
        except (OSError, ValueError, csv.Error):
            raise CaptureError("Closed segment manifest is invalid or unavailable") from None

    def _terminate(self) -> None:
        if self._process is not None:
            if self._process.poll() is None:
                self._process.kill()
            self._process.wait(timeout=self.policy.shutdown_seconds)
            if self._process.stdin is not None:
                self._process.stdin.close()
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def stop(self) -> list[ClosedSegment]:
        self._stopped = True
        if self._process is None:
            return []
        try:
            if self._process.poll() is None and self._process.stdin is not None:
                try:
                    self._process.communicate(input=b"q\n", timeout=self.policy.shutdown_seconds)
                except (OSError, subprocess.TimeoutExpired):
                    self._terminate()
            return self._closed()
        finally:
            self._terminate()

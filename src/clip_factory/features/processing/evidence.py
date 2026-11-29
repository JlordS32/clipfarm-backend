import hashlib
import json
import re
import subprocess
import tempfile
import wave
from fractions import Fraction
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

from clip_factory.infrastructure.cpu import media_threads

FRAME_SAMPLER_ID = "ffmpeg-observed-pts-v1"
WHISPER_TRANSCRIBER_ID = "whisper-small-cpu-int8-v1"
FRAME_TIME_BASE = re.compile(r"\[Parsed_showinfo_\d+ @ [^]]+\] config in time_base: (\d+)/(\d+)")
FRAME_PRESENTATION_TIME = re.compile(r"\[Parsed_showinfo_\d+ @ [^]]+\] n:\s*0\s+pts:\s*(-?\d+)\s")


class Word(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)


class Transcript(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_digest: str
    producer: str
    words: list[Word]


class Transcriber(Protocol):
    def transcribe(self, source: Path, cache: Path) -> Transcript: ...


class WhisperTranscriber:
    def __init__(self, model: str = "small") -> None:
        self.model_name = model
        self._model: Any = None

    def transcribe(self, source: Path, cache: Path) -> Transcript:
        from faster_whisper import WhisperModel

        with source.open("rb") as incoming:
            digest = hashlib.file_digest(incoming, "sha256").hexdigest()
        producer = f"faster-whisper:1.2.1:{self.model_name}:cpu:int8:v1"
        key = hashlib.sha256(f"{digest}:{producer}".encode()).hexdigest()
        cache.mkdir(parents=True, exist_ok=True)
        saved = cache / f"{key}.json"
        with self._cache_lock(saved):
            if saved.exists():
                return Transcript.model_validate_json(saved.read_text(encoding="utf-8"))
        if self._model is None:
            self._model = WhisperModel(
                self.model_name, device="cpu", compute_type="int8", cpu_threads=media_threads()
            )
        with tempfile.TemporaryDirectory(prefix=f"{key}-", dir=cache) as scratch:
            return self._transcribe_uncached(source, saved, Path(scratch), digest, producer)

    def _transcribe_uncached(
        self, source: Path, saved: Path, scratch: Path, digest: str, producer: str
    ) -> Transcript:
        wav = scratch / "audio.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-y",
                "-i",
                str(source),
                "-ac",
                "1",
                "-ar",
                "16000",
                str(wav),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        with wave.open(str(wav)) as audio:
            pcm = (
                np.frombuffer(audio.readframes(audio.getnframes()), dtype=np.int16).astype(
                    np.float32
                )
                / 32768
            )
        # Decoding through FFmpeg avoids PyAV version-specific metadata arguments.
        segments, _ = self._model.transcribe(pcm, word_timestamps=True, vad_filter=True)
        words = [
            Word(text=w.word.strip(), start_ms=round(w.start * 1000), end_ms=round(w.end * 1000))
            for segment in segments
            for w in (segment.words or [])
        ]
        result = Transcript(source_digest=digest, producer=producer, words=words)
        temporary = scratch / "transcript.json"
        temporary.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        with self._cache_lock(saved):
            if saved.exists():
                return Transcript.model_validate_json(saved.read_text(encoding="utf-8"))
            temporary.replace(saved)
        return result

    @staticmethod
    def _cache_lock(saved: Path) -> FileLock:
        cache_lock_seconds = 10
        return FileLock(str(saved) + ".lock", timeout=cache_lock_seconds)


def sample_frames(
    source: Path, directory: Path, duration_ms: int, limit: int = 12
) -> list[dict[str, object]]:
    if duration_ms <= 0 or limit <= 0:
        raise ValueError("Frame sampling requires positive duration and frame count")
    directory.mkdir(parents=True, exist_ok=True)
    origin = _source_origin(source)
    frames: list[dict[str, object]] = []
    fallback_timestamps: list[Fraction] | None = None
    for index in range(limit):
        timestamp = round(duration_ms * (index + 0.5) / limit)
        output = directory / f"frame-{index}.jpg"
        extracted = _extract_frame(source, output, str(timestamp / 1000), origin)
        frame: dict[str, object] = {
            "id": f"frame-{index}",
            "requested_timestamp_ms": timestamp,
            "file": str(output.resolve()),
        }
        if extracted is None:
            if fallback_timestamps is None:
                fallback_timestamps = _frame_timestamps(source, duration_ms, origin)
            requested = Fraction(timestamp, 1000)
            preceding = [value for value in fallback_timestamps if 0 <= value <= requested]
            if not preceding:
                raise ValueError("Frame sampling found no actual frame before the requested time")
            selected = max(preceding)
            microseconds = selected * 1000000
            floored = microseconds.numerator // microseconds.denominator
            seek = f"{floored // 1000000}.{floored % 1000000:06}"
            extracted = _extract_frame(source, output, seek, origin)
            if extracted is None:
                raise ValueError("Frame sampling produced no image at the actual frame timestamp")
            frame.update(
                sampling_method="preceding-frame-fallback",
            )
        if not 0 <= extracted < Fraction(duration_ms, 1000):
            raise ValueError("Decoded frame timestamp falls outside the source duration")
        frame.update(
            timestamp_ms=round(extracted * 1000),
            selected_timestamp_seconds=str(extracted),
        )
        frames.append(frame)
    return frames


def _extract_frame(source: Path, output: Path, seek: str, origin: Fraction) -> Fraction | None:
    output.unlink(missing_ok=True)
    result = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "info",
            "-y",
            "-copyts",
            "-ss",
            seek,
            "-i",
            str(source),
            "-map",
            "0:v:0",
            "-frames:v",
            "1",
            "-vf",
            "scale=960:-2,showinfo",
            "-fps_mode",
            "passthrough",
            str(output),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if not output.is_file():
        return None
    result.check_returncode()
    time_base = FRAME_TIME_BASE.search(result.stderr)
    frame_time = FRAME_PRESENTATION_TIME.search(result.stderr)
    if time_base is None or frame_time is None:
        raise ValueError("Decoded frame has no observed presentation timestamp")
    return Fraction(int(frame_time[1]) * int(time_base[1]), int(time_base[2])) - origin


def _source_origin(source: Path) -> Fraction:
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=start_pts,time_base:format=start_time",
            "-of",
            "json",
            str(source),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    data = json.loads(result.stdout)
    format_origin = data.get("format", {}).get("start_time")
    if format_origin is not None:
        return Fraction(format_origin)
    streams = data.get("streams", [])
    if streams and "start_pts" in streams[0] and "time_base" in streams[0]:
        return Fraction(streams[0]["start_pts"]) * Fraction(streams[0]["time_base"])
    raise ValueError("Source has no observed timeline origin")


def _frame_timestamps(source: Path, duration_ms: int, origin: Fraction) -> list[Fraction]:
    maximum_scan_seconds = 120
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-read_intervals",
            f"%+{min(duration_ms / 1000, maximum_scan_seconds)}",
            "-show_frames",
            "-show_entries",
            "frame=best_effort_timestamp:stream=time_base",
            "-of",
            "json",
            str(source),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    if not streams or "time_base" not in streams[0]:
        raise ValueError("Source has no observed video time base")
    time_base = Fraction(streams[0]["time_base"])
    return [
        Fraction(frame["best_effort_timestamp"]) * time_base - origin
        for frame in data.get("frames", [])
        if "best_effort_timestamp" in frame
    ]

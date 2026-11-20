import hashlib
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field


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
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
        with tempfile.TemporaryDirectory(prefix=f"{key}-", dir=cache) as scratch:
            return self._transcribe_uncached(source, saved, Path(scratch), digest, producer)

    def _transcribe_uncached(
        self, source: Path, saved: Path, scratch: Path, digest: str, producer: str
    ) -> Transcript:
        wav = scratch / "audio.wav"
        subprocess.run(
            [
                "ffmpeg",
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
    directory.mkdir(parents=True, exist_ok=True)
    frames: list[dict[str, object]] = []
    for index in range(limit):
        timestamp = round(duration_ms * (index + 0.5) / limit)
        output = directory / f"frame-{index}.jpg"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                str(timestamp / 1000),
                "-i",
                str(source),
                "-frames:v",
                "1",
                "-vf",
                "scale=960:-2",
                str(output),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        if not output.is_file():
            raise ValueError("Frame sampling produced no image")
        frames.append(
            {"id": f"frame-{index}", "timestamp_ms": timestamp, "file": str(output.resolve())}
        )
    return frames

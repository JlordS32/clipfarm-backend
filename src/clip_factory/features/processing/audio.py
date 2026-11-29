import subprocess
import wave
from pathlib import Path

import numpy as np


def audio_energy(source: Path, scratch: Path) -> list[float]:
    sample_rate = 16000
    wav = scratch / "energy.wav"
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
            str(sample_rate),
            str(wav),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return pcm_energy(wav)


def pcm_energy(wav: Path) -> list[float]:
    # Per-second RMS level in dBFS of a 16-bit mono WAV.
    with wave.open(str(wav)) as incoming:
        sample_rate = incoming.getframerate()
        samples = np.frombuffer(incoming.readframes(incoming.getnframes()), dtype=np.int16).astype(
            float
        )
    pcm_scale = 32768
    samples /= pcm_scale
    seconds = len(samples) // sample_rate
    if not seconds:
        return []
    levels = samples[: seconds * sample_rate].reshape(seconds, sample_rate)
    return [float(x) for x in 20 * np.log10(np.sqrt((levels**2).mean(axis=1) + 1e-9))]

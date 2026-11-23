import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median
from typing import Literal

SignalFamily = Literal["audio", "audience", "dialogue", "visual"]
SIGNAL_STEP_MS = 1000
AUDIO_RISE_PRODUCER = "audio-rise-v1"
MAXIMUM_SIGNAL_NAME_LENGTH = 64


@dataclass(frozen=True)
class SignalSeries:
    """One detector's view of a recording on the shared timeline: one value per SIGNAL_STEP_MS from the recording
    start. None marks a step the detector did not observe, which is unavailable, never zero."""

    name: str
    family: SignalFamily
    producer: str
    values: tuple[float | None, ...]
    # A step nominates a candidate only at or above this raw value, so a quiet recording's top percentile is not
    # mistaken for a moment. It never stops the signal from supporting a candidate another signal nominated.
    minimum_peak: float = 0.0

    def __post_init__(self) -> None:
        if not 0 < len(self.name) <= MAXIMUM_SIGNAL_NAME_LENGTH or not self.producer:
            raise ValueError("Signal series need a bounded name and a producer")
        if any(value is not None and not math.isfinite(value) for value in self.values):
            raise ValueError("Signal values must be finite")

    @property
    def available(self) -> bool:
        return any(value is not None for value in self.values)

    def shifted_earlier(self, delay_ms: int) -> "SignalSeries":
        """Moves a reaction signal back by its delay so it lines up with the moment that caused it."""
        steps = max(0, round(delay_ms / SIGNAL_STEP_MS))
        if not steps:
            return self
        values = self.values[steps:] + (None,) * min(steps, len(self.values))
        return SignalSeries(self.name, self.family, self.producer, values, self.minimum_peak)


def audio_rise_series(
    levels: Sequence[float | None],
    *,
    baseline_seconds: int = 300,
    warmup_seconds: int = 10,
    minimum_dbfs: float = -25.0,
    minimum_peak_db: float = 6.0,
) -> SignalSeries:
    """Per-second dB rise over the rolling median of the preceding levels, the same measure the live detector
    thresholds. Quiet seconds score zero; seconds without audio stay unavailable."""
    baseline: list[float] = []
    values: list[float | None] = []
    for level in levels:
        if level is None:
            values.append(None)
            continue
        rise = level - median(baseline) if len(baseline) >= warmup_seconds else 0.0
        values.append(max(0.0, rise) if level >= minimum_dbfs else 0.0)
        baseline = [*baseline, level][-baseline_seconds:]
    return SignalSeries("audio_rise", "audio", AUDIO_RISE_PRODUCER, tuple(values), minimum_peak_db)

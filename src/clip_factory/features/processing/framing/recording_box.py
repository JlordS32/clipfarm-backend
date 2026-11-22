from collections.abc import Sequence
from typing import Final, Literal

from .contracts import (
    MINIMUM_FRAMING_SAMPLES,
    MINIMUM_FRAMING_SPAN_MS,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
)

RECORDING_BOX_PRODUCER: Final = "recording-webcam-box-v1"
RECORDING_BOX_MEANING: Final = (
    "the webcam box is set once for the whole recording; webcams do not move within a stream"
)
RecordingBoxOrigin = Literal["detected", "owner"]


def recording_box_plan(
    source_digest: str,
    width: int,
    height: int,
    frames: Sequence[tuple[str, int]],
    box: NormalizedRectangle,
    origin: RecordingBoxOrigin,
) -> FramingPlan | None:
    """A framing plan that applies the recording's webcam box to every sampled frame of one clip. Returns None when
    the clip has too few distinct sampled frames to carry a plan."""
    samples = sorted(
        {timestamp: (frame_id, timestamp) for frame_id, timestamp in frames}.values(),
        key=lambda s: s[1],
    )
    if (
        len(samples) < MINIMUM_FRAMING_SAMPLES
        or samples[-1][1] - samples[0][1] < MINIMUM_FRAMING_SPAN_MS
    ):
        return None
    evidence = [
        FramingEvidence(frame_id=frame_id, timestamp_ms=timestamp, observation="recording_box")
        for frame_id, timestamp in samples
    ]
    return FramingPlan(
        producer=RECORDING_BOX_PRODUCER,
        source_digest=source_digest,
        source_width=width,
        source_height=height,
        supported=True,
        webcam_rect=box,
        confidence=1.0,
        confidence_meaning=RECORDING_BOX_MEANING,
        support_count=len(evidence),
        sample_count=len(evidence),
        evidence=evidence,
        reason=f"{origin}_recording_box",
    )

import math
from dataclasses import dataclass

from .contracts import (
    MINIMUM_FRAMING_CONFIDENCE,
    MINIMUM_FRAMING_SAMPLES,
    MINIMUM_FRAMING_SPAN_MS,
    MINIMUM_FRAMING_SUPPORT,
)

MAXIMUM_POLICY_SAMPLES = 64
HAAR_CLASSIFIER_FILENAME = "haarcascade_frontalface_default.xml"


@dataclass(frozen=True)
class FramingPolicy:
    maximum_samples: int = 12
    minimum_samples: int = MINIMUM_FRAMING_SAMPLES
    minimum_span_ms: int = MINIMUM_FRAMING_SPAN_MS
    minimum_support: float = MINIMUM_FRAMING_SUPPORT
    minimum_confidence: float = MINIMUM_FRAMING_CONFIDENCE
    minimum_face_width: float = 0.025
    maximum_face_width: float = 0.18
    minimum_face_height: float = 0.04
    maximum_face_height: float = 0.28
    maximum_face_area: float = 0.04
    edge_band: float = 0.25
    minimum_overlap: float = 0.5
    maximum_center_drift: float = 0.04
    maximum_scale_ratio: float = 1.5
    context_width_scale: float = 4.0
    context_height_scale: float = 3.0
    minimum_context_area: float = 0.015
    maximum_context_area: float = 0.22
    minimum_context_aspect: float = 0.7
    maximum_context_aspect: float = 3.0
    maximum_image_aspect_error: float = 0.02
    maximum_image_pixels: int = 16777216
    maximum_image_bytes: int = 16777216
    haar_scale_factor: float = 1.1
    haar_minimum_neighbors: int = 6
    haar_minimum_pixels: int = 20

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or not math.isfinite(value) or value <= 0
            for value in self.__dict__.values()
        ):
            raise ValueError("Framing policy values must be finite and positive")
        counts = (
            self.maximum_samples,
            self.minimum_samples,
            self.minimum_span_ms,
            self.maximum_image_pixels,
            self.maximum_image_bytes,
            self.haar_minimum_neighbors,
            self.haar_minimum_pixels,
        )
        if any(not isinstance(value, int) for value in counts):
            raise ValueError("Framing count and byte limits must be integers")
        if (
            not MINIMUM_FRAMING_SAMPLES
            <= self.minimum_samples
            <= self.maximum_samples
            <= MAXIMUM_POLICY_SAMPLES
        ):
            raise ValueError("Framing sample limits must be bounded and ordered")
        if any(
            value > 1
            for value in (
                self.minimum_support,
                self.minimum_confidence,
                self.maximum_face_width,
                self.maximum_face_height,
                self.maximum_face_area,
                self.edge_band,
                self.minimum_overlap,
                self.maximum_center_drift,
                self.maximum_context_area,
                self.maximum_image_aspect_error,
            )
        ):
            raise ValueError("Normalized framing thresholds must not exceed one")
        if (
            self.minimum_face_width > self.maximum_face_width
            or self.minimum_face_height > self.maximum_face_height
            or self.minimum_context_area > self.maximum_context_area
            or self.minimum_context_aspect > self.maximum_context_aspect
            or self.maximum_scale_ratio < 1
            or self.haar_scale_factor <= 1
        ):
            raise ValueError("Framing policy thresholds are inconsistent")
        if (
            self.minimum_support < MINIMUM_FRAMING_SUPPORT
            or self.minimum_confidence < MINIMUM_FRAMING_CONFIDENCE
            or self.minimum_span_ms < MINIMUM_FRAMING_SPAN_MS
        ):
            raise ValueError("Framing policy cannot weaken minimum support requirements")


DEFAULT_FRAMING_POLICY = FramingPolicy()

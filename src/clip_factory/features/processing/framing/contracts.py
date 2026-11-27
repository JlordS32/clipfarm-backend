import math
import re
from pathlib import Path
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

# v3 finds the webcam overlay box itself (YuNet face seed, static straight borders, remembered per streamer).
FRAMING_ESTIMATOR_ID: Final = "opencv-yunet-webcam-box-v3"
# v2 picks the webcam as the edge face that persists across frames instead of requiring exactly one face each.
PERSISTENT_EDGE_ESTIMATOR_ID: Final = "opencv-haar-persistent-edge-v2"
CONFIDENCE_MEANING = "heuristic temporal face-region agreement; not webcam probability"
SOURCE_DIGEST = re.compile(r"[0-9a-f]{64}")
# `webcam_border` (v3) means the webcam overlay's border is visible in the frame, with or without the streamer's face.
# `recording_box` means the frame uses the webcam box set once for its recording, detected earlier or drawn by the owner.
FaceObservation = Literal[
    "single_edge_face",
    "webcam_border",
    "recording_box",
    "no_face",
    "ambiguous",
    "unsupported",
    "unreadable",
]
MINIMUM_FRAMING_SAMPLES = 4
MINIMUM_FRAMING_CONFIDENCE = 0.7
MINIMUM_FRAMING_SUPPORT = 0.8
MINIMUM_FRAMING_SPAN_MS = 1000


class PixelRectangle(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, revalidate_instances="always"
    )
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


# The smallest side, as a share of the frame, of a webcam box the owner draws for a recording or one clip.
SMALLEST_WEBCAM_SIDE = 0.03


class NormalizedRectangle(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False, revalidate_instances="always"
    )
    x: float = Field(ge=0, lt=1)
    y: float = Field(ge=0, lt=1)
    width: float = Field(gt=0, le=1)
    height: float = Field(gt=0, le=1)

    @model_validator(mode="after")
    def contained(self) -> "NormalizedRectangle":
        if self.x + self.width > 1 or self.y + self.height > 1:
            raise ValueError("Rectangle must be contained in the source")
        return self

    @classmethod
    def from_pixels(
        cls, rectangle: PixelRectangle, source_width: int, source_height: int
    ) -> "NormalizedRectangle":
        if source_width <= 0 or source_height <= 0:
            raise ValueError("Source dimensions must be positive")
        if (
            rectangle.x + rectangle.width > source_width
            or rectangle.y + rectangle.height > source_height
        ):
            raise ValueError("Pixel rectangle must be contained in the source")
        return cls(
            x=rectangle.x / source_width,
            y=rectangle.y / source_height,
            width=rectangle.width / source_width,
            height=rectangle.height / source_height,
        )

    def to_pixels(self, source_width: int, source_height: int) -> PixelRectangle:
        if source_width <= 0 or source_height <= 0:
            raise ValueError("Source dimensions must be positive")
        left = math.floor(self.x * source_width)
        top = math.floor(self.y * source_height)
        right = min(source_width, math.ceil((self.x + self.width) * source_width))
        bottom = min(source_height, math.ceil((self.y + self.height) * source_height))
        return PixelRectangle(x=left, y=top, width=right - left, height=bottom - top)


class FaceDetections(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, revalidate_instances="always"
    )
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    faces: list[NormalizedRectangle]


class FramingEvidence(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, revalidate_instances="always"
    )
    frame_id: str = Field(min_length=1)
    timestamp_ms: int = Field(ge=0)
    face: NormalizedRectangle | None = None
    observation: FaceObservation


class FramingPlan(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False, revalidate_instances="always"
    )
    producer: str = Field(
        default=FRAMING_ESTIMATOR_ID, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$"
    )
    source_digest: str
    source_width: int = Field(gt=0)
    source_height: int = Field(gt=0)
    supported: bool
    webcam_rect: NormalizedRectangle | None = None
    confidence: float = Field(ge=0, le=1)
    confidence_meaning: str = CONFIDENCE_MEANING
    support_count: int = Field(ge=0)
    sample_count: int = Field(ge=0)
    evidence: list[FramingEvidence]
    reason: str = Field(min_length=1)

    @model_validator(mode="after")
    def consistent(self) -> "FramingPlan":
        if not SOURCE_DIGEST.fullmatch(self.source_digest):
            raise ValueError("Framing requires a SHA256 source digest")
        if self.support_count > self.sample_count or self.sample_count != len(self.evidence):
            raise ValueError("Framing support must describe the observed samples")
        if self.supported != (self.webcam_rect is not None):
            raise ValueError("Only supported framing may carry a crop rectangle")
        eligible = [
            item
            for item in self.evidence
            if item.observation in ("webcam_border", "recording_box")
            or (item.observation == "single_edge_face" and item.face is not None)
        ]
        if self.support_count > len(eligible):
            raise ValueError("Framing support cannot exceed eligible face observations")
        if self.supported and (
            self.support_count < MINIMUM_FRAMING_SAMPLES
            or self.confidence < MINIMUM_FRAMING_CONFIDENCE
            or self.support_count / self.sample_count < MINIMUM_FRAMING_SUPPORT
            or len({item.timestamp_ms for item in self.evidence}) != self.sample_count
            or max(item.timestamp_ms for item in self.evidence)
            - min(item.timestamp_ms for item in self.evidence)
            < MINIMUM_FRAMING_SPAN_MS
        ):
            raise ValueError("Supported framing requires sufficient distinct temporal evidence")
        return self

    @property
    def layout(self) -> Literal["blur", "webcam"]:
        return "webcam" if self.supported else "blur"


class FaceDetector(Protocol):
    def detect(self, image: Path) -> FaceDetections: ...


class FaceDetectionUnavailable(RuntimeError):
    pass


class FramingEstimator(Protocol):
    def estimate(
        self, frames: list[dict[str, object]], source_digest: str, width: int, height: int
    ) -> FramingPlan: ...

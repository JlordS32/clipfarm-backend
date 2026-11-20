from .contracts import (
    CONFIDENCE_MEANING,
    FRAMING_ESTIMATOR_ID,
    FaceDetections,
    FaceDetectionUnavailable,
    FaceDetector,
    FramingEstimator,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
    PixelRectangle,
)
from .detector import HaarFaceDetector
from .estimator import HaarConsensusFramingEstimator
from .policy import DEFAULT_FRAMING_POLICY, FramingPolicy

FRAMING_PRODUCER = FRAMING_ESTIMATOR_ID

__all__ = [
    "CONFIDENCE_MEANING",
    "DEFAULT_FRAMING_POLICY",
    "FRAMING_ESTIMATOR_ID",
    "FRAMING_PRODUCER",
    "FaceDetectionUnavailable",
    "FaceDetections",
    "FaceDetector",
    "FramingEstimator",
    "FramingEvidence",
    "FramingPlan",
    "FramingPolicy",
    "HaarConsensusFramingEstimator",
    "HaarFaceDetector",
    "NormalizedRectangle",
    "PixelRectangle",
]

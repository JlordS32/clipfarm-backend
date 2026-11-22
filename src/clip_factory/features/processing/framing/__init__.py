from .box_estimator import WebcamBoxFramingEstimator
from .contracts import (
    CONFIDENCE_MEANING,
    FRAMING_ESTIMATOR_ID,
    PERSISTENT_EDGE_ESTIMATOR_ID,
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
from .legacy_estimator import LEGACY_FRAMING_ESTIMATOR_ID, LegacyHaarConsensusFramingEstimator
from .policy import DEFAULT_FRAMING_POLICY, FramingPolicy

FRAMING_PRODUCER = FRAMING_ESTIMATOR_ID

__all__ = [
    "CONFIDENCE_MEANING",
    "DEFAULT_FRAMING_POLICY",
    "FRAMING_ESTIMATOR_ID",
    "FRAMING_PRODUCER",
    "LEGACY_FRAMING_ESTIMATOR_ID",
    "PERSISTENT_EDGE_ESTIMATOR_ID",
    "FaceDetectionUnavailable",
    "FaceDetections",
    "FaceDetector",
    "FramingEstimator",
    "FramingEvidence",
    "FramingPlan",
    "FramingPolicy",
    "HaarConsensusFramingEstimator",
    "HaarFaceDetector",
    "LegacyHaarConsensusFramingEstimator",
    "NormalizedRectangle",
    "PixelRectangle",
    "WebcamBoxFramingEstimator",
]

from .box_estimator import WebcamBoxFramingEstimator
from .contracts import (
    CONFIDENCE_MEANING,
    FRAMING_ESTIMATOR_ID,
    PERSISTENT_EDGE_ESTIMATOR_ID,
    SMALLEST_WEBCAM_SIDE,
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
from .recording_box import RECORDING_BOX_PRODUCER, RecordingBoxOrigin, recording_box_plan

FRAMING_PRODUCER = FRAMING_ESTIMATOR_ID

__all__ = [
    "CONFIDENCE_MEANING",
    "DEFAULT_FRAMING_POLICY",
    "FRAMING_ESTIMATOR_ID",
    "FRAMING_PRODUCER",
    "LEGACY_FRAMING_ESTIMATOR_ID",
    "PERSISTENT_EDGE_ESTIMATOR_ID",
    "RECORDING_BOX_PRODUCER",
    "SMALLEST_WEBCAM_SIDE",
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
    "RecordingBoxOrigin",
    "WebcamBoxFramingEstimator",
    "recording_box_plan",
]

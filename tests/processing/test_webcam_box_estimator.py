import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from clip_factory.features.processing.framing import (
    FRAMING_ESTIMATOR_ID,
    FaceDetectionUnavailable,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
    WebcamBoxFramingEstimator,
)

DIGEST = "d" * 64
WIDTH, HEIGHT = 640, 360
# The overlay sits docked to the left edge like a typical streamer cam: x 0-150, y 140-230.
CAM = (0, 140, 150, 230)
FACE = (55.0, 160.0, 30.0, 36.0)


def overlay_frames(directory: Path, count: int = 8) -> list[dict[str, object]]:
    """Gameplay that changes every frame around a fixed webcam overlay with a bright border."""
    random = np.random.default_rng(7)
    frames = []
    for index in range(count):
        # Smooth moving texture, like game scenery; raw per-pixel noise has colour steps everywhere, unlike footage.
        noise = random.integers(0, 255, (HEIGHT, WIDTH, 3), dtype=np.uint8)
        image = cv2.normalize(cv2.GaussianBlur(noise, (0, 0), 8), None, 0, 255, cv2.NORM_MINMAX)
        left, top, right, bottom = CAM
        image[top:bottom, left:right] = (60, 70, 80)
        cv2.rectangle(image, (left + 40, top + 20), (left + 100, top + 80), (30, 30, 30), -1)
        cv2.rectangle(image, (left, top), (right - 1, bottom - 1), (240, 240, 240), 3)
        path = directory / f"frame-{index}.png"
        cv2.imwrite(str(path), image)
        frames.append(
            {
                "id": f"frame-{index}",
                "timestamp_ms": index * 1000,
                "file": str(path),
                "source_digest": DIGEST,
            }
        )
    return frames


class WebcamBoxEstimatorTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.frames = overlay_frames(Path(temporary.name))

    def test_a_steady_face_grows_to_the_webcam_border(self) -> None:
        # A game character's face moves between frames and must not be mistaken for the cam.
        faces = iter([[FACE, (300.0 + 25 * index, 120.0, 30.0, 36.0)] for index in range(8)])
        plan = WebcamBoxFramingEstimator(lambda _: next(faces)).estimate(
            self.frames, DIGEST, WIDTH, HEIGHT
        )
        self.assertTrue(plan.supported, plan.reason)
        self.assertEqual(plan.reason, "webcam_box_found")
        self.assertEqual(plan.producer, FRAMING_ESTIMATOR_ID)
        assert plan.webcam_rect is not None
        rect = plan.webcam_rect
        self.assertAlmostEqual(rect.x, CAM[0] / WIDTH, delta=0.02)
        self.assertAlmostEqual(rect.y, CAM[1] / HEIGHT, delta=0.03)
        self.assertAlmostEqual(rect.x + rect.width, CAM[2] / WIDTH, delta=0.02)
        self.assertAlmostEqual(rect.y + rect.height, CAM[3] / HEIGHT, delta=0.03)
        self.assertTrue(all(item.observation == "webcam_border" for item in plan.evidence))

    def test_a_remembered_box_is_reused_when_no_face_is_visible_if_its_border_is_there(
        self,
    ) -> None:
        known = NormalizedRectangle(x=0.0, y=140 / HEIGHT, width=150 / WIDTH, height=90 / HEIGHT)
        plan = WebcamBoxFramingEstimator(lambda _: []).estimate_with_hints(
            self.frames, DIGEST, WIDTH, HEIGHT, [known]
        )
        self.assertTrue(plan.supported, plan.reason)
        self.assertEqual(plan.reason, "remembered_webcam_box")
        self.assertEqual(plan.webcam_rect, known)

    def test_a_remembered_box_without_its_border_is_not_reused(self) -> None:
        elsewhere = NormalizedRectangle(x=0.7, y=0.1, width=0.2, height=0.25)
        plan = WebcamBoxFramingEstimator(lambda _: []).estimate_with_hints(
            self.frames, DIGEST, WIDTH, HEIGHT, [elsewhere]
        )
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "no_webcam_border")

    def test_no_face_and_no_memory_falls_back(self) -> None:
        plan = WebcamBoxFramingEstimator(lambda _: []).estimate(self.frames, DIGEST, WIDTH, HEIGHT)
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "no_stable_face")
        self.assertEqual(plan.sample_count, 8)

    def test_an_unavailable_detector_falls_back_instead_of_failing(self) -> None:
        def unavailable(_: object) -> list[tuple[float, float, float, float]]:
            raise FaceDetectionUnavailable("model missing")

        plan = WebcamBoxFramingEstimator(unavailable).estimate(self.frames, DIGEST, WIDTH, HEIGHT)
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "face_detector_unavailable")

    def test_border_evidence_without_a_face_counts_as_support_in_the_contract(self) -> None:
        evidence = [
            FramingEvidence(
                frame_id=f"frame-{index}", timestamp_ms=index * 1000, observation="webcam_border"
            )
            for index in range(5)
        ]
        plan = FramingPlan(
            source_digest=DIGEST,
            source_width=WIDTH,
            source_height=HEIGHT,
            supported=True,
            webcam_rect=NormalizedRectangle(x=0.0, y=0.4, width=0.23, height=0.25),
            confidence=1.0,
            support_count=5,
            sample_count=5,
            evidence=evidence,
            reason="remembered_webcam_box",
        )
        self.assertTrue(plan.supported)


if __name__ == "__main__":
    unittest.main()

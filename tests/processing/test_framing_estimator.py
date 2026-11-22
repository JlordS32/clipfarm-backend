import math
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from clip_factory.features.processing.framing import (
    DEFAULT_FRAMING_POLICY,
    FaceDetections,
    FaceDetectionUnavailable,
    FramingPlan,
    FramingPolicy,
    HaarConsensusFramingEstimator,
    HaarFaceDetector,
    NormalizedRectangle,
    PixelRectangle,
)

SOURCE_DIGEST = "a" * 64
SOURCE_WIDTH = 1920
SOURCE_HEIGHT = 1080
EDGE_FACE = NormalizedRectangle(x=0.08, y=0.1, width=0.08, height=0.12)


class FixtureFaceDetector:
    def __init__(
        self, faces: list[list[NormalizedRectangle]], *, width: int = 960, height: int = 540
    ) -> None:
        self.faces = faces
        self.width = width
        self.height = height
        self.paths: list[Path] = []

    def detect(self, image: Path) -> FaceDetections:
        self.paths.append(image)
        index = int(image.stem.split("-")[-1])
        return FaceDetections(width=self.width, height=self.height, faces=self.faces[index])


def sampled_frames(count: int = 6) -> list[dict[str, object]]:
    return [
        {
            "id": f"frame-{index}",
            "timestamp_ms": index * 1000,
            "file": f"sample-{index}.jpg",
            "source_digest": SOURCE_DIGEST,
        }
        for index in range(count)
    ]


class FramingContractTests(unittest.TestCase):
    def test_rectangles_reject_nonfinite_out_of_bounds_and_untyped_values(self) -> None:
        invalid = [
            {"x": math.nan},
            {"y": math.inf},
            {"width": 0.0},
            {"height": -0.1},
            {"x": 0.95, "width": 0.1},
            {"y": 0.95, "height": 0.1},
            {"x": "0.1"},
        ]
        for update in invalid:
            with self.subTest(update=update), self.assertRaises(ValidationError):
                NormalizedRectangle.model_validate({**EDGE_FACE.model_dump(), **update})

    def test_pixel_conversion_preserves_containment_across_source_sizes(self) -> None:
        for width, height in [(1920, 1080), (960, 540), (9, 16), (35, 23)]:
            original = PixelRectangle(
                x=width // 4, y=height // 4, width=width // 2, height=height // 2
            )
            normalized = NormalizedRectangle.from_pixels(original, width, height)
            converted = normalized.to_pixels(width, height)
            self.assertLessEqual(converted.x, original.x)
            self.assertLessEqual(converted.y, original.y)
            self.assertGreaterEqual(converted.x + converted.width, original.x + original.width)
            self.assertGreaterEqual(converted.y + converted.height, original.y + original.height)
            self.assertLessEqual(converted.x + converted.width, width)
            self.assertLessEqual(converted.y + converted.height, height)
        with self.assertRaises(ValueError):
            NormalizedRectangle.from_pixels(PixelRectangle(x=8, y=0, width=3, height=1), 10, 10)
        with self.assertRaises(ValueError):
            EDGE_FACE.to_pixels(0, 100)

    def test_supported_plan_cannot_be_constructed_without_temporal_evidence(self) -> None:
        with self.assertRaises(ValidationError):
            FramingPlan(
                source_digest=SOURCE_DIGEST,
                source_width=1920,
                source_height=1080,
                supported=True,
                webcam_rect=EDGE_FACE,
                confidence=1.0,
                support_count=0,
                sample_count=0,
                evidence=[],
                reason="invented",
            )

    def test_policy_rejects_unbounded_counts_nonfinite_or_weakened_acceptance(self) -> None:
        for update in [
            {"maximum_samples": 100000},
            {"minimum_confidence": math.nan},
            {"minimum_samples": 1},
            {"minimum_support": 0.1},
        ]:
            with self.subTest(update=update), self.assertRaises(ValueError):
                FramingPolicy(**{**DEFAULT_FRAMING_POLICY.__dict__, **update})


class FramingConsensusTests(unittest.TestCase):
    def estimate(
        self,
        observations: list[list[NormalizedRectangle]],
        frames: list[dict[str, object]] | None = None,
    ) -> FramingPlan:
        detector = FixtureFaceDetector(observations)
        return HaarConsensusFramingEstimator(detector).estimate(
            sampled_frames(len(observations)) if frames is None else frames,
            SOURCE_DIGEST,
            SOURCE_WIDTH,
            SOURCE_HEIGHT,
        )

    def test_persistent_single_edge_face_supports_bounded_source_bound_context(self) -> None:
        faces = [
            [EDGE_FACE.model_copy(update={"x": EDGE_FACE.x + index * 0.001})] for index in range(6)
        ]
        plan = self.estimate(faces)
        self.assertTrue(plan.supported)
        self.assertEqual(plan.source_digest, SOURCE_DIGEST)
        self.assertEqual((plan.source_width, plan.source_height), (SOURCE_WIDTH, SOURCE_HEIGHT))
        self.assertEqual(plan.support_count, 6)
        self.assertGreaterEqual(plan.confidence, DEFAULT_FRAMING_POLICY.minimum_confidence)
        self.assertIn("not webcam probability", plan.confidence_meaning)
        assert plan.webcam_rect is not None
        crop = plan.webcam_rect.to_pixels(SOURCE_WIDTH, SOURCE_HEIGHT)
        self.assertLess(crop.width * crop.height, SOURCE_WIDTH * SOURCE_HEIGHT / 4)
        self.assertEqual(plan.reason, "persistent_edge_face_heuristic")

    def test_missing_face_is_an_observation_not_proof_camera_is_absent(self) -> None:
        plan = self.estimate([[]] * 6)
        self.assertFalse(plan.supported)
        self.assertIsNone(plan.webcam_rect)
        self.assertEqual(plan.layout, "blur")
        self.assertEqual(plan.reason, "no_face_observed")

    def test_multiple_faces_central_faces_and_large_gameplay_faces_fall_back(self) -> None:
        another = NormalizedRectangle(x=0.8, y=0.1, width=0.08, height=0.12)
        central = NormalizedRectangle(x=0.46, y=0.4, width=0.08, height=0.12)
        large = NormalizedRectangle(x=0.01, y=0.01, width=0.4, height=0.4)
        for observations, reason in [
            ([[EDGE_FACE, another]] * 6, "multiple_faces_ambiguous"),
            ([[central]] * 6, "unsupported_face_region"),
            ([[large]] * 6, "unsupported_face_region"),
        ]:
            with self.subTest(reason=reason):
                plan = self.estimate(observations)
                self.assertFalse(plan.supported)
                self.assertEqual(plan.reason, reason)

    def test_moving_region_and_scene_change_do_not_form_a_webcam_consensus(self) -> None:
        moving = [[EDGE_FACE.model_copy(update={"x": x})] for x in [0.04, 0.09, 0.14, 0.19]]
        changed = [[EDGE_FACE]] * 3 + [[EDGE_FACE.model_copy(update={"x": 0.8})]] * 3
        for faces in [moving, changed]:
            plan = self.estimate(faces)
            self.assertFalse(plan.supported)
            self.assertEqual(plan.reason, "insufficient_face_support")

    def test_transient_extra_faces_do_not_hide_a_persistent_webcam(self) -> None:
        character = NormalizedRectangle(x=0.5, y=0.45, width=0.08, height=0.12)
        passerby = NormalizedRectangle(x=0.85, y=0.7, width=0.06, height=0.09)
        faces = [
            [EDGE_FACE],
            [EDGE_FACE, character],
            [EDGE_FACE, passerby, character],
            [EDGE_FACE],
            [EDGE_FACE, passerby],
            [EDGE_FACE],
        ]
        plan = self.estimate(faces)
        self.assertTrue(plan.supported)
        self.assertEqual(plan.support_count, 6)
        self.assertEqual(plan.reason, "persistent_edge_face_heuristic")
        self.assertTrue(all(item.face == EDGE_FACE for item in plan.evidence))

    def test_duplicate_actual_timestamps_cannot_inflate_support(self) -> None:
        frames = sampled_frames()
        for frame in frames:
            frame["timestamp_ms"] = 0
        plan = self.estimate([[EDGE_FACE]] * 6, frames)
        self.assertFalse(plan.supported)
        self.assertEqual(plan.sample_count, 1)
        self.assertEqual(plan.reason, "insufficient_distinct_samples")

    def test_missing_final_observation_prevents_claiming_full_temporal_coverage(self) -> None:
        plan = self.estimate([[EDGE_FACE]] * 5 + [[]])
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "incomplete_temporal_coverage")

    def test_budgeted_sampling_includes_last_scene_and_does_not_only_use_prefix(self) -> None:
        observations = [[EDGE_FACE]] * 99 + [[EDGE_FACE.model_copy(update={"x": 0.8})]]
        detector = FixtureFaceDetector(observations)
        plan = HaarConsensusFramingEstimator(detector).estimate(
            sampled_frames(100),
            SOURCE_DIGEST,
            SOURCE_WIDTH,
            SOURCE_HEIGHT,
        )
        self.assertEqual(len(detector.paths), DEFAULT_FRAMING_POLICY.maximum_samples)
        self.assertEqual(plan.evidence[-1].frame_id, "frame-99")
        self.assertFalse(plan.supported)

    def test_wrong_source_invalid_metadata_and_wrong_aspect_cannot_select_a_crop(self) -> None:
        frames = sampled_frames()
        frames[0]["source_digest"] = "b" * 64
        self.assertEqual(self.estimate([[EDGE_FACE]] * 6, frames).reason, "invalid_sample_metadata")
        with self.assertRaises(ValueError):
            HaarConsensusFramingEstimator().estimate([], "not-a-digest", 1920, 1080)
        detector = FixtureFaceDetector([[EDGE_FACE]] * 6, width=540, height=960)
        plan = HaarConsensusFramingEstimator(detector).estimate(
            sampled_frames(), SOURCE_DIGEST, 1920, 1080
        )
        self.assertFalse(plan.supported)

    def test_unavailable_detector_and_unreadable_samples_are_explicit(self) -> None:
        class UnavailableDetector:
            def detect(self, image: Path) -> FaceDetections:
                raise FaceDetectionUnavailable("No classifier")

        plan = HaarConsensusFramingEstimator(UnavailableDetector()).estimate(
            sampled_frames(),
            SOURCE_DIGEST,
            SOURCE_WIDTH,
            SOURCE_HEIGHT,
        )
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "face_detector_unavailable")

        class UnreadableDetector:
            def detect(self, image: Path) -> FaceDetections:
                raise OSError("Sample unreadable")

        plan = HaarConsensusFramingEstimator(UnreadableDetector()).estimate(
            sampled_frames(),
            SOURCE_DIGEST,
            SOURCE_WIDTH,
            SOURCE_HEIGHT,
        )
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "unreadable_sample")

    def test_detector_cannot_bypass_rectangle_validation_with_model_copy(self) -> None:
        invalid = EDGE_FACE.model_copy(update={"width": math.inf})
        plan = self.estimate([[invalid]] * 6)
        self.assertFalse(plan.supported)
        self.assertEqual(plan.reason, "unreadable_sample")


class NativeHaarSmokeTests(unittest.TestCase):
    def test_bundled_classifier_reads_bounded_blank_image_without_detecting_webcam(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "blank.pgm"
            width, height = 160, 90
            path.write_bytes(f"P5\n{width} {height}\n255\n".encode() + bytes(width * height))
            detections = HaarFaceDetector().detect(path)
            self.assertEqual((detections.width, detections.height), (width, height))
            self.assertEqual(detections.faces, [])


if __name__ == "__main__":
    unittest.main()

import unittest

from clip_factory.features.editorial import EvidencePacket, SourceFrameReference, with_recording_box
from clip_factory.features.processing import (
    RECORDING_BOX_PRODUCER,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
    recording_box_plan,
)

DIGEST = "e" * 64
FRAMES = [(f"frame-{index}", index * 1000) for index in range(6)]
CAM = NormalizedRectangle(x=0.0, y=0.4, width=0.23, height=0.24)
FOUND = NormalizedRectangle(x=0.7, y=0.05, width=0.25, height=0.25)


def packet(found: NormalizedRectangle | None) -> EvidencePacket:
    evidence = [
        FramingEvidence(
            frame_id=frame_id,
            timestamp_ms=timestamp,
            observation="webcam_border" if found else "no_face",
        )
        for frame_id, timestamp in FRAMES
    ]
    framing = FramingPlan(
        source_digest=DIGEST,
        source_width=1920,
        source_height=1080,
        supported=found is not None,
        webcam_rect=found,
        confidence=1.0 if found else 0.0,
        support_count=len(evidence) if found else 0,
        sample_count=len(evidence),
        evidence=evidence,
        reason="webcam_box_found" if found else "no_stable_face",
    )
    return EvidencePacket(
        packet_id="source",
        duration_ms=10_000,
        source_credit={},
        transcript=[],
        frames=[],
        candidates=[],
        source_digest=DIGEST,
        framing=framing,
        source_frames=tuple(
            SourceFrameReference(frame_id=frame_id, timestamp_ms=timestamp)
            for frame_id, timestamp in FRAMES
        ),
    )


class RecordingBoxTests(unittest.TestCase):
    def test_the_recording_box_frames_every_sampled_frame(self) -> None:
        plan = recording_box_plan(DIGEST, 1920, 1080, FRAMES, CAM, "owner")
        assert plan is not None
        self.assertTrue(plan.supported)
        self.assertEqual(plan.webcam_rect, CAM)
        self.assertEqual(plan.producer, RECORDING_BOX_PRODUCER)
        self.assertEqual(plan.reason, "owner_recording_box")
        self.assertEqual(plan.support_count, len(FRAMES))

    def test_too_few_frames_cannot_carry_a_plan(self) -> None:
        self.assertIsNone(recording_box_plan(DIGEST, 1920, 1080, FRAMES[:3], CAM, "owner"))

    def test_a_detected_recording_box_fills_a_clip_without_its_own(self) -> None:
        framed = with_recording_box(packet(None), CAM, "detected")
        assert framed.framing is not None
        self.assertEqual(framed.framing.webcam_rect, CAM)

    def test_a_clip_keeps_its_own_box_over_a_detected_one(self) -> None:
        framed = with_recording_box(packet(FOUND), CAM, "detected")
        assert framed.framing is not None
        self.assertEqual(framed.framing.webcam_rect, FOUND)

    def test_the_owners_box_wins_over_the_clips_own(self) -> None:
        framed = with_recording_box(packet(FOUND), CAM, "owner")
        assert framed.framing is not None
        self.assertEqual(framed.framing.webcam_rect, CAM)

    def test_no_recording_box_leaves_the_packet_alone(self) -> None:
        original = packet(None)
        self.assertIs(with_recording_box(original, None, None), original)


if __name__ == "__main__":
    unittest.main()

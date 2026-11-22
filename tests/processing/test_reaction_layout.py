import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import cv2

from clip_factory.app.pipeline.preparation import prepare_packet
from clip_factory.features.editorial import Decision, EvidencePacket, validate_decision
from clip_factory.features.imports import SourceCredit, import_source
from clip_factory.features.processing import (
    FFmpegRenderer,
    FramingEvidence,
    FramingPlan,
    NormalizedRectangle,
    Transcript,
    validate_render,
)
from clip_factory.features.storage import FilesystemArtifactStore


class ReactionLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=320x180:r=30,drawbox=x=0:y=0:w=80:h=90:color=red:t=fill",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=16000",
                "-t",
                "2",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                str(self.source),
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        with self.source.open("rb") as incoming:
            self.digest = hashlib.file_digest(incoming, "sha256").hexdigest()
        self.plan = FramingPlan(
            source_digest=self.digest,
            source_width=320,
            source_height=180,
            supported=True,
            webcam_rect=NormalizedRectangle(x=0.0, y=0.0, width=0.25, height=0.5),
            confidence=1.0,
            support_count=4,
            sample_count=4,
            evidence=[
                FramingEvidence(
                    frame_id=f"frame-{i}",
                    timestamp_ms=i * 500,
                    face=NormalizedRectangle(x=0.04, y=0.05, width=0.05, height=0.1),
                    observation="single_edge_face",
                )
                for i in range(4)
            ],
            reason="Deterministic geometry fixture, not a real face-detection result",
        )
        self.transcript = Transcript(source_digest=self.digest, producer="fixture", words=[])

    def test_native_reaction_layout_preserves_camera_and_gameplay_panels(self) -> None:
        clip = FFmpegRenderer().render(
            self.source,
            self.transcript,
            0,
            2000,
            "",
            "react",
            self.root / "render",
            framing=self.plan,
        )
        validate_render(clip, 2000)
        image = self.root / "output.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(clip), "-frames:v", "1", str(image)],
            check=True,
            capture_output=True,
            timeout=30,
        )
        pixels = cv2.imread(str(image))
        self.assertIsNotNone(pixels)
        camera = pixels[320, 540]
        gameplay = pixels[1280, 540]
        self.assertGreater(int(camera[2]), int(camera[0]) + 100)
        self.assertGreater(int(gameplay[0]), int(gameplay[2]) + 100)

    def test_stacked_layout_puts_camera_title_band_and_filled_gameplay_in_order(self) -> None:
        clip = FFmpegRenderer().render(
            self.source,
            self.transcript,
            0,
            2000,
            "",
            "stack",
            self.root / "stack",
            framing=self.plan,
        )
        validate_render(clip, 2000)
        image = self.root / "stack.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", "0.5", "-i", str(clip), "-frames:v", "1", str(image)],
            check=True,
            capture_output=True,
            timeout=30,
        )
        pixels = cv2.imread(str(image))
        self.assertIsNotNone(pixels)
        camera, band, gameplay = pixels[350, 540], pixels[790, 540], pixels[1500, 540]
        self.assertGreater(int(camera[2]), int(camera[0]) + 100)
        self.assertTrue(all(int(channel) > 230 for channel in band))
        self.assertGreater(int(gameplay[0]), int(gameplay[2]) + 100)

    def test_native_reaction_layout_rejects_a_different_source(self) -> None:
        invalid = self.plan.model_copy(update={"source_digest": "a" * 64})
        with self.assertRaisesRegex(ValueError, "does not match"):
            FFmpegRenderer().render(
                self.source,
                self.transcript,
                0,
                2000,
                "",
                "react",
                self.root / "invalid",
                framing=invalid,
            )
        self.assertFalse((self.root / "invalid" / "clip.mp4").exists())

    def test_editorial_cannot_select_reaction_without_script_evidence(self) -> None:
        packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=2000,
            source_credit={},
            transcript=[{"id": "word-0"}],
            frames=[],
            candidates=[],
        )
        decision = Decision(
            packet_id="fixture",
            disposition="keep",
            reason="fixture",
            start_ms=0,
            end_ms=2000,
            title="fixture",
            caption="",
            layout="react",
            evidence_ids=["word-0"],
            concerns=[],
        )
        with self.assertRaisesRegex(ValueError, "supported webcam"):
            validate_decision(decision, packet)
        packet = packet.model_copy(update={"framing": self.plan, "source_digest": "b" * 64})
        with self.assertRaisesRegex(ValueError, "another source"):
            validate_decision(decision, packet)

    def test_bad_estimator_identity_is_rejected_before_packet_publication(self) -> None:
        store = FilesystemArtifactStore(self.root / "store")
        identifier = import_source(
            self.source, SourceCredit("fixture", "https://example.com/video"), store
        )
        work = self.root / "bad-estimate"
        work.mkdir()
        transcriber = Mock()
        transcriber.transcribe.return_value = self.transcript
        detector = Mock()
        detector.detect.return_value = []
        ranker = Mock()
        ranker.rank.return_value = []
        estimator = Mock()
        estimator.estimate.return_value = self.plan.model_copy(update={"source_digest": "b" * 64})
        with self.assertRaisesRegex(ValueError, "does not match"):
            prepare_packet(
                identifier, store, transcriber, detector, ranker, work, framing_estimator=estimator
            )
        self.assertFalse((work / "packet.json").exists())

    def test_framing_cannot_invent_source_observation_ids_or_timestamps(self) -> None:
        with self.assertRaisesRegex(ValueError, "sampled source frames"):
            EvidencePacket(
                packet_id="fixture",
                duration_ms=2000,
                source_credit={},
                transcript=[],
                frames=[],
                candidates=[],
                source_digest=self.digest,
                framing=self.plan,
            )

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from clip_factory.app.pipeline.editing import edit_until_review, render_preview
from clip_factory.app.pipeline.offline import run_pipeline
from clip_factory.app.pipeline.preparation import PreparedSource
from clip_factory.features.detection import HeuristicDetector, ScoreRanker
from clip_factory.features.editorial import Decision, EvidencePacket, PreviewAssessment
from clip_factory.features.processing import FFmpegRenderer, Transcript, Word, validate_render
from clip_factory.features.storage import FilesystemArtifactStore


class StubAgent:
    def __init__(self, disposition: str = "keep", preview: str = "accept") -> None:
        self.calls = 0
        self.disposition = disposition
        self.preview = preview

    def select(self, packet: EvidencePacket, directory: str) -> Decision:
        self.calls += 1
        return Decision.model_validate(
            {
                "packet_id": packet.packet_id,
                "disposition": self.disposition,
                "reason": "test case",
                "start_ms": 0,
                "end_ms": 1000,
                "title": "Fixture",
                "caption": "Fixture credit",
                "layout": "blur",
                "evidence_ids": ["word-0"],
                "concerns": [],
            }
        )

    def assess(
        self, packet: EvidencePacket, decision: Decision, directory: str
    ) -> PreviewAssessment:
        self.calls += 1
        return PreviewAssessment.model_validate(
            {
                "packet_id": packet.packet_id,
                "outcome": self.preview,
                "reason": "test preview",
                "replacement": decision.model_dump() if self.preview == "revise" else None,
            }
        )


class PipelineTests(unittest.TestCase):
    def test_preview_failures_preserve_rendered_revision_in_report(self) -> None:
        packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=1000,
            source_credit={},
            transcript=[{"id": "word-0", "text": "fixture"}],
            frames=[],
            candidates=[],
        )
        for failure in ("sampling", "assessment", "invalid_assessment", "invalid_citation"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as root:
                work = Path(root)
                video = work / "source.mp4"
                video.write_bytes(b"fixture")
                store = FilesystemArtifactStore(work / "store")
                agent = Mock(wraps=StubAgent())
                agent.calls = 1
                agent.executions = []
                if failure == "assessment":
                    agent.assess.side_effect = RuntimeError("editorial unavailable")
                elif failure == "invalid_assessment":
                    agent.assess.return_value = PreviewAssessment(
                        packet_id="other", outcome="accept", reason="wrong source", replacement=None
                    )
                elif failure == "invalid_citation":
                    invalid = (
                        StubAgent()
                        .select(packet, "unused")
                        .model_copy(update={"evidence_ids": ["preview-revision-99-frame-0"]})
                    )
                    agent.assess.return_value = PreviewAssessment(
                        packet_id="fixture",
                        outcome="revise",
                        reason="invalid reference",
                        replacement=invalid,
                    )
                transcriber = Mock()
                transcriber.transcribe.return_value = Transcript(
                    source_digest="fixture", producer="fixture", words=[]
                )
                renderer = Mock()
                renderer.render.return_value = video
                with (
                    patch(
                        "clip_factory.app.pipeline.offline.prepare_packet",
                        return_value=PreparedSource(
                            packet, video, transcriber.transcribe.return_value
                        ),
                    ),
                    patch("clip_factory.app.pipeline.editing.validate_render"),
                    patch(
                        "clip_factory.app.pipeline.editing.sample_frames",
                        return_value=[],
                        side_effect=ValueError("sampling failed")
                        if failure == "sampling"
                        else None,
                    ),
                ):
                    report = json.loads(
                        run_pipeline(
                            "fixture",
                            store,
                            transcriber,
                            HeuristicDetector(),
                            ScoreRanker(),
                            agent,
                            renderer,
                            work / "runs",
                            framing_estimator=Mock(),
                        ).read_text()
                    )
                self.assertEqual(report["status"], "needs_review")
                self.assertEqual(report["revision"], 0)
                self.assertEqual(
                    store.path_for(report["clip_artifact_id"]).read_bytes(), b"fixture"
                )
                self.assertIn("error", report)
                self.assertIn("post_caption", report)
                self.assertEqual(renderer.render.call_count, 1)

    def test_revision_preserves_prior_preview_citations_with_unique_frame_ids(self) -> None:
        packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=1000,
            source_credit={},
            transcript=[{"id": "word-0", "text": "fixture"}],
            frames=[],
            candidates=[],
        )
        agent = StubAgent()
        decision = agent.select(packet, "unused")
        seen: list[EvidencePacket] = []

        def assess(preview: EvidencePacket, edit: Decision, directory: str) -> PreviewAssessment:
            agent.calls += 1
            seen.append(preview)
            replacement = edit.model_copy(update={"evidence_ids": [str(preview.frames[0]["id"])]})
            return PreviewAssessment(
                packet_id="fixture",
                outcome="revise" if len(seen) == 1 else "accept",
                reason="fixture",
                replacement=replacement if len(seen) == 1 else None,
            )

        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            clip = work / "clip.mp4"
            clip.write_bytes(b"fixture")
            renderer = Mock()
            renderer.render.return_value = clip
            with (
                patch.object(agent, "assess", side_effect=assess),
                patch("clip_factory.app.pipeline.editing.validate_render"),
                patch(
                    "clip_factory.app.pipeline.editing.sample_frames",
                    side_effect=lambda *a, **k: [
                        {"id": "frame-0", "timestamp_ms": 500, "file": str(a[1] / "frame.jpg")}
                    ],
                ),
            ):
                result = edit_until_review(
                    clip,
                    Transcript(source_digest="fixture", producer="fixture", words=[]),
                    decision,
                    packet,
                    renderer,
                    agent,
                    FilesystemArtifactStore(work / "store"),
                    work,
                )
            prior = seen[0].frames[0]
            self.assertIn(prior, seen[1].frames)
            self.assertEqual(len({str(f["id"]) for f in seen[1].frames}), 2)
            self.assertLessEqual(len(seen[1].frames), 12)
            self.assertEqual(result["evidence_catalog"][str(prior["id"])], prior)
            self.assertEqual(result["status"], "ready_for_review")

    def test_preview_keeps_cited_source_frames_within_its_budget(self) -> None:
        frames = [
            {"id": f"frame-{i}", "timestamp_ms": i * 1000, "file": "fixture.jpg"} for i in range(12)
        ]
        packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=12000,
            source_credit={},
            transcript=[],
            frames=frames,
            candidates=[],
        )
        decision = Decision(
            packet_id="fixture",
            disposition="keep",
            reason="fixture",
            start_ms=9000,
            end_ms=11000,
            title="Fixture",
            caption="",
            layout="blur",
            evidence_ids=["frame-9", "frame-10"],
            concerns=[],
        )
        renderer = Mock()
        renderer.render.return_value = Path("fixture.mp4")
        with (
            tempfile.TemporaryDirectory() as root,
            patch("clip_factory.app.pipeline.editing.validate_render"),
            patch("clip_factory.app.pipeline.editing.sample_frames", return_value=[]),
        ):
            _, preview = render_preview(
                Path("source.mp4"),
                Transcript(source_digest="fixture", producer="fixture", words=[]),
                decision,
                packet,
                renderer,
                Path(root),
            )
            self.assertTrue({"frame-9", "frame-10"}.issubset({f["id"] for f in preview.frames}))
            self.assertLessEqual(len(preview.frames), 12)

    def test_reject_skips_renderer_and_revisions_are_bounded(self) -> None:
        packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=1000,
            source_credit={},
            transcript=[{"id": "word-0", "text": "fixture"}],
            frames=[],
            candidates=[],
        )
        transcript = Transcript(source_digest="fixture", producer="fixture", words=[])
        for disposition, preview, renders, calls in [
            ("reject", "accept", 0, 1),
            ("keep", "accept", 1, 2),
            ("keep", "revise", 2, 3),
        ]:
            with (
                self.subTest(disposition=disposition, preview=preview),
                tempfile.TemporaryDirectory() as root,
            ):
                work = Path(root)
                video = work / "fake.mp4"
                video.write_bytes(b"orchestration stub, not a real video")
                renderer = Mock()
                renderer.render.return_value = video
                transcriber = Mock()
                transcriber.transcribe.return_value = transcript
                agent = StubAgent(disposition, preview)
                with (
                    patch(
                        "clip_factory.app.pipeline.offline.prepare_packet",
                        return_value=PreparedSource(
                            packet, video, transcriber.transcribe.return_value
                        ),
                    ),
                    patch("clip_factory.app.pipeline.editing.sample_frames", return_value=[]),
                    patch("clip_factory.app.pipeline.editing.validate_render"),
                ):
                    path = run_pipeline(
                        "fixture",
                        FilesystemArtifactStore(work / "store"),
                        transcriber,
                        HeuristicDetector(),
                        ScoreRanker(),
                        agent,
                        renderer,
                        work / "runs",
                        framing_estimator=Mock(),
                    )
                result = json.loads(path.read_text())
                self.assertEqual(renderer.render.call_count, renders)
                self.assertEqual(result["editorial_calls"], calls)
                self.assertFalse(result["owner_approved"])
                if preview == "revise":
                    self.assertEqual(result["status"], "needs_review")

    def test_native_render_with_captions_and_audio_decodes(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            work = Path(root)
            source = work / "fixture.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=size=160x90:rate=10",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=16000",
                    "-t",
                    "1",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            transcript = Transcript(
                source_digest="fixture",
                producer="fixture",
                words=[Word(text=r"{\pos(1,1)} test", start_ms=0, end_ms=900)],
            )
            output = FFmpegRenderer().render(
                source, transcript, 0, 1000, "Synthetic codec test", "blur", work / "render"
            )
            media = validate_render(output, 1000)
            self.assertEqual((media.width, media.height), (1080, 1920))
            self.assertTrue(media.has_audio)

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock, patch

from clip_factory.app.components import (
    DEFAULT_REGISTRY,
    ComponentConfig,
    ComponentRegistry,
    resolve_components,
)
from clip_factory.app.pipeline.offline import run_pipeline
from clip_factory.app.pipeline.stages import StageActions
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.detection import Candidate
from clip_factory.features.editorial import (
    Decision,
    EvidencePacket,
    PreviewAssessment,
    SourceFrameReference,
)
from clip_factory.features.imports import (
    SourceCredit,
    SourceRegistrar,
    import_source,
    pipeline_snapshot,
)
from clip_factory.features.processing import (
    FRAMING_ESTIMATOR_ID,
    WHISPER_TRANSCRIBER_ID,
    CustomLayoutSpec,
    FFmpegRenderer,
    FramingPlan,
    NormalizedRectangle,
    Transcript,
    WebcamBoxFramingEstimator,
    Word,
    validate_render,
)
from clip_factory.features.storage import FilesystemArtifactStore

TEST_CONFIG = ComponentConfig("test-proposals-v1", "test-reverse-v1")


class FixtureTranscriber:
    def transcribe(self, source: Path, cache: Path) -> Transcript:
        return Transcript(
            source_digest=hashlib.sha256(source.read_bytes()).hexdigest(),
            producer="test-transcript-v1",
            words=[Word(text="fixture", start_ms=1100, end_ms=1800)],
        )


class FixtureDetector:
    def detect(
        self, transcript: Transcript, energy: list[float], duration_ms: int
    ) -> list[Candidate]:
        return [
            Candidate(
                candidate_id=str(index),
                source_digest=transcript.source_digest,
                start_ms=index * 1000,
                end_ms=(index + 1) * 1000,
                score=float(index),
                producer="test-proposals-v1",
            )
            for index in range(2)
        ]


class ReverseRanker:
    def rank(self, candidates: list[Candidate]) -> list[Candidate]:
        return list(reversed(candidates))


class FixtureAgent:
    calls = 0

    def select(self, packet: EvidencePacket, directory: str) -> Decision:
        self.calls += 1
        first = packet.candidates[0]
        return Decision(
            packet_id=packet.packet_id,
            disposition="keep",
            reason="contract fixture",
            start_ms=int(str(first["start_ms"])),
            end_ms=int(str(first["end_ms"])),
            title="Fixture",
            caption="Fixture",
            layout="blur",
            evidence_ids=["word-0"],
            concerns=[],
        )

    def assess(
        self, packet: EvidencePacket, decision: Decision, directory: str
    ) -> PreviewAssessment:
        self.calls += 1
        return PreviewAssessment(
            packet_id=packet.packet_id, outcome="accept", reason="fixture", replacement=None
        )


def fixture_registry() -> ComponentRegistry:
    return ComponentRegistry(
        detectors={**DEFAULT_REGISTRY.detectors, TEST_CONFIG.detector_id: FixtureDetector},
        rankers={**DEFAULT_REGISTRY.rankers, TEST_CONFIG.ranker_id: ReverseRanker},
        transcribers={WHISPER_TRANSCRIBER_ID: FixtureTranscriber},
        # The webcam-box estimator with no faces: no model download in tests.
        framing_estimators={
            **DEFAULT_REGISTRY.framing_estimators,
            FRAMING_ESTIMATOR_ID: lambda: WebcamBoxFramingEstimator(lambda _: []),
        },
    )


class ComponentSubstitutionTests(unittest.TestCase):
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
                "color=size=160x90:rate=30",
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
        self.store = FilesystemArtifactStore(self.root / "store", max_bytes=10000000)
        self.credit = SourceCredit("fixture", "https://example.com/source")
        self.source_id = import_source(self.source, self.credit, self.store)

    def test_settings_and_non_preparation_stages_do_not_construct_algorithms(self) -> None:
        factory = Mock(side_effect=AssertionError("Unexpected algorithm construction"))
        config = ComponentConfig()
        registry = ComponentRegistry({config.detector_id: factory}, {config.ranker_id: factory})
        with patch("clip_factory.app.components.DEFAULT_REGISTRY", registry):
            settings = ServiceSettings(database_url="unused", artifact_root=self.store.root)
            claim = {"snapshot": pipeline_snapshot("fixture"), "context": {}, "stage": "render"}
            actions = StageActions(
                Mock(), settings, claim, Path(self.temporary.name) / "validation"
            )
            with patch.object(actions, "render", return_value=({}, None)):
                actions.execute()
            factory.assert_not_called()

    def test_named_configuration_drives_real_preparation_and_downstream_render(self) -> None:
        resolved = resolve_components(TEST_CONFIG, fixture_registry())
        report = json.loads(
            run_pipeline(
                self.source_id,
                self.store,
                FixtureTranscriber(),
                resolved.detector,
                resolved.ranker,
                FixtureAgent(),
                FFmpegRenderer(),
                self.root / "runs",
                framing_estimator=resolved.framing_estimator,
                component_ids=resolved.config.snapshot(),
            ).read_text()
        )
        self.assertEqual(report["status"], "ready_for_review")
        self.assertEqual(report["decision"]["start_ms"], 1000)
        self.assertEqual(report["component_ids"], TEST_CONFIG.snapshot())
        self.assertFalse(report["owner_approved"])
        validate_render(self.store.path_for(report["clip_artifact_id"]), 1000)

    def test_automated_render_applies_owner_layout_and_falls_back_without_framing(self) -> None:
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        packet = EvidencePacket(
            packet_id="source-window",
            duration_ms=2000,
            source_credit={},
            transcript=[{"id": "word-0"}],
            frames=[],
            candidates=[{"start_ms": 1000, "end_ms": 2000}],
            source_digest=digest,
            source_frames=tuple(
                SourceFrameReference(frame_id=f"frame-{index}", timestamp_ms=timestamp)
                for index, timestamp in enumerate((0, 500, 1000, 1500))
            ),
            framing=FramingPlan(
                source_digest=digest,
                source_width=160,
                source_height=90,
                supported=False,
                confidence=0,
                support_count=0,
                sample_count=0,
                evidence=[],
                reason="no webcam detected",
            ),
        )
        decision = FixtureAgent().select(packet, "")
        transcript = FixtureTranscriber().transcribe(self.source, self.root)
        owner_box = NormalizedRectangle(x=0.05, y=0.08, width=0.3, height=0.4)
        for preference, override, box, expected in (
            ("stack", None, None, "fill"),
            ("blur", "fill", None, "fill"),
            ("fill", "auto", None, "blur"),
            ("fill", "stack", (owner_box, "owner"), "stack"),
        ):
            with self.subTest(preference=preference, override=override):
                settings = ServiceSettings(
                    database_url="unused",
                    default_clip_layout=preference,
                    artifact_root=self.store.root,
                )
                actions = StageActions(
                    MagicMock(),
                    settings,
                    {
                        "stage": "render",
                        "run_id": "fixture",
                        "revision": 0,
                        "snapshot": pipeline_snapshot("fixture"),
                        "context": {
                            "packet_artifact_id": "packet",
                            "transcript_artifact_id": "transcript",
                            "decision": decision.model_dump(),
                        },
                        "source_metadata": {
                            "origin": {"scan_id": "scan"},
                            "media_artifact_id": "a" * 64,
                        },
                    },
                    self.root,
                )
                with (
                    patch(
                        "clip_factory.app.pipeline.stages.recording_clip_layout",
                        return_value=override,
                    ),
                    patch("clip_factory.app.pipeline.stages.recording_box", return_value=box),
                    patch(
                        "clip_factory.app.pipeline.stages.render_preview",
                        return_value=(self.source, packet),
                    ) as render,
                    patch("clip_factory.app.pipeline.stages.validate_render", return_value=Mock()),
                    patch.object(actions.artifacts, "packet", return_value=packet),
                    patch.object(actions.artifacts, "load", return_value=transcript.model_dump()),
                    patch.object(actions.artifacts, "put", return_value="clip"),
                    patch.object(actions.artifacts, "persist_packet", return_value="preview"),
                ):
                    outcome = actions.execute()
                self.assertEqual(render.call_args.args[2].layout, expected)
                self.assertEqual(outcome["result"]["decision"]["layout"], expected)
                if box is not None:
                    self.assertEqual(render.call_args.args[3].framing.webcam_rect, owner_box)

    def test_custom_layout_is_copied_into_the_run_and_kept_on_rerender(self) -> None:
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        packet = EvidencePacket(
            packet_id="source-window",
            duration_ms=2000,
            source_credit={},
            transcript=[{"id": "word-0"}],
            frames=[],
            candidates=[{"start_ms": 1000, "end_ms": 2000}],
            source_digest=digest,
        )
        decision = FixtureAgent().select(packet, "")
        transcript = FixtureTranscriber().transcribe(self.source, self.root)
        gameplay = {"source": "gameplay", "frame": {"x": 0, "y": 0, "width": 1080, "height": 1920}}
        webcam = {"source": "webcam", "frame": {"x": 0, "y": 0, "width": 1080, "height": 640}}

        def layout(panel: dict[str, object], centre_y: int = 1500) -> CustomLayoutSpec:
            return CustomLayoutSpec.model_validate(
                {
                    "background": {"kind": "blur"},
                    "panels": [panel],
                    "captions": {"centre_y": centre_y},
                }
            )

        saved, edited = layout(gameplay), layout(gameplay, 1600)
        preference = "custom:0b1e8c1a-1111-4222-8333-123456789abc"
        for stored, context_spec, expected_spec, expected_layout in (
            (saved, None, saved, decision.layout),
            (layout(webcam), None, None, "fill"),
            (edited, saved.model_dump(), saved, decision.layout),
            (None, None, None, decision.layout),
        ):
            with self.subTest(stored=stored, context_spec=context_spec):
                settings = ServiceSettings(
                    database_url="unused",
                    default_clip_layout=preference,
                    artifact_root=self.store.root,
                )
                context: dict[str, object] = {
                    "packet_artifact_id": "packet",
                    "transcript_artifact_id": "transcript",
                    "decision": decision.model_dump(),
                }
                if context_spec is not None:
                    context["layout_spec"] = context_spec
                actions = StageActions(
                    MagicMock(),
                    settings,
                    {
                        "stage": "render",
                        "run_id": "fixture",
                        "revision": 0,
                        "snapshot": pipeline_snapshot("fixture"),
                        "context": context,
                        "source_metadata": {"origin": {}, "media_artifact_id": "a" * 64},
                    },
                    self.root,
                )
                with (
                    patch(
                        "clip_factory.app.pipeline.stages.custom_layout_spec", return_value=stored
                    ),
                    patch("clip_factory.app.pipeline.stages.recording_box", return_value=None),
                    patch(
                        "clip_factory.app.pipeline.stages.render_preview",
                        return_value=(self.source, packet),
                    ) as render,
                    patch("clip_factory.app.pipeline.stages.validate_render", return_value=Mock()),
                    patch.object(actions.artifacts, "packet", return_value=packet),
                    patch.object(actions.artifacts, "load", return_value=transcript.model_dump()),
                    patch.object(actions.artifacts, "put", return_value="clip"),
                    patch.object(actions.artifacts, "persist_packet", return_value="preview"),
                ):
                    outcome = actions.execute()
                self.assertEqual(render.call_args.args[6], expected_spec)
                self.assertEqual(render.call_args.args[2].layout, expected_layout)
                self.assertEqual(
                    outcome["result"]["layout_spec"],
                    expected_spec.model_dump() if expected_spec is not None else None,
                )

    def test_unknown_component_identifiers_fail_closed(self) -> None:
        for config in (
            ComponentConfig(detector_id="arbitrary.module:Factory"),
            ComponentConfig(ranker_id="unknown"),
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                resolve_components(config)
        with self.assertRaises(ValueError):
            ServiceSettings(database_url="unused", detector_id="unknown")

    def test_invalid_detector_and_ranker_outputs_stop_before_editorial(self) -> None:
        transcript = FixtureTranscriber().transcribe(self.source, self.root)
        valid = FixtureDetector().detect(transcript, [], 2000)
        bad_cases: list[tuple[list[Candidate], list[Candidate]]] = [
            ([valid[0].model_copy(update={"source_digest": "wrong"})], []),
            ([valid[0].model_copy(update={"start_ms": -1})], []),
            ([valid[0].model_copy(update={"end_ms": 2001})], []),
            ([valid[0].model_copy(update={"score": float("nan")})], []),
            ([valid[0], valid[0]], []),
            (valid, [valid[0].model_copy(update={"candidate_id": "invented"})]),
            (valid, [valid[0].model_copy(update={"end_ms": 999})]),
            (valid, [valid[0].model_copy(update={"score": float("inf")})]),
            (valid, [valid[0], valid[0]]),
        ]
        for index, (proposals, ranked) in enumerate(bad_cases):
            with self.subTest(index=index):
                detector = Mock()
                detector.detect.return_value = proposals
                ranker = Mock()
                ranker.rank.return_value = ranked
                config = ComponentConfig("bad-detector", "bad-ranker")
                resolved = resolve_components(
                    config,
                    ComponentRegistry(
                        {config.detector_id: lambda detector=detector: detector},
                        {config.ranker_id: lambda ranker=ranker: ranker},
                    ),
                )
                agent = Mock()
                agent.calls = 0
                agent.executions = []
                renderer = Mock()
                report = json.loads(
                    run_pipeline(
                        self.source_id,
                        self.store,
                        FixtureTranscriber(),
                        resolved.detector,
                        resolved.ranker,
                        agent,
                        renderer,
                        self.root / "invalid-runs",
                        framing_estimator=resolved.framing_estimator,
                    ).read_text()
                )
                self.assertEqual(report["status"], "needs_review")
                self.assertIn("error", report)
                agent.select.assert_not_called()
                renderer.render.assert_not_called()

    def test_submission_and_worker_preserve_recorded_component_configuration(self) -> None:
        queue = Mock()
        queue.submit.side_effect = lambda *args, **kwargs: {
            "snapshot": args[2],
            "metadata": args[1],
        }
        submitted = SourceRegistrar(
            queue,
            self.store,
            self.root / "work",
            storage_limit_bytes=10000000,
            detector_id=TEST_CONFIG.detector_id,
            ranker_id=TEST_CONFIG.ranker_id,
        ).submit_file(self.source, self.credit, "configured-model", "test-key")
        self.assertEqual(submitted["snapshot"]["detector_id"], TEST_CONFIG.detector_id)
        snapshot = pipeline_snapshot("configured-model", **TEST_CONFIG.snapshot())
        claim: dict[str, Any] = {
            "context": {},
            "snapshot": snapshot,
            "stage": "prepare",
            "run_id": "run-1",
            "source_metadata": submitted["metadata"],
        }
        workspace = self.root / "attempt"
        workspace.mkdir()
        # With the editor on, prepare hands the moment to selection.
        settings = ServiceSettings(
            database_url="unused", artifact_root=self.store.root, editorial_enabled=True
        )
        self.assertNotEqual(settings.detector_id, TEST_CONFIG.detector_id)
        with (
            patch("clip_factory.app.components.DEFAULT_REGISTRY", fixture_registry()),
            patch("clip_factory.app.pipeline.stages.remembered_webcam_boxes", return_value=[]),
            patch("clip_factory.app.pipeline.stages.recording_box", return_value=None),
        ):
            result = StageActions(queue, settings, claim, workspace).execute()
        self.assertEqual(result["next_stage"], "select")
        self.assertEqual([c["candidate_id"] for c in result["result"]["candidates"]], ["1", "0"])

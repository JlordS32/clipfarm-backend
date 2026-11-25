import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, Mock, patch

from clip_factory.app.components import ComponentConfig
from clip_factory.app.pipeline.stages import StageActions
from clip_factory.features.editorial import (
    AS_PICKED_REASON,
    EditorialDisabled,
    EvidencePacket,
    as_picked_decision,
    validate_decision,
)

DIGEST = "a" * 64


def packet(duration_ms: int, *, words: bool = True) -> EvidencePacket:
    transcript = (
        [{"id": "word-0", "start_ms": 100, "end_ms": 500, "text": "no way"}] if words else []
    )
    return EvidencePacket(
        packet_id="packet",
        duration_ms=duration_ms,
        source_credit={},
        transcript=transcript,
        frames=[],
        candidates=[],
        source_digest=DIGEST,
    )


class AsPickedDecisionTests(unittest.TestCase):
    def test_a_short_window_is_rendered_whole_and_passes_validation(self) -> None:
        source = packet(37_000)
        decision = as_picked_decision(source, "Kai Cenat Live", 25_000)
        self.assertEqual((decision.start_ms, decision.end_ms), (0, 37_000))
        self.assertEqual((decision.disposition, decision.reason), ("keep", AS_PICKED_REASON))
        self.assertEqual((decision.layout, decision.title), ("blur", "Kai Cenat Live"))
        validate_decision(decision, source)

    def test_a_long_window_keeps_the_minute_around_the_peak(self) -> None:
        self.assertEqual(as_picked_decision(packet(120_000), "t", 70_000).start_ms, 40_000)
        self.assertEqual(as_picked_decision(packet(120_000), "t", 118_000).start_ms, 60_000)
        self.assertEqual(as_picked_decision(packet(120_000), "t", None).start_ms, 0)
        self.assertEqual(as_picked_decision(packet(120_000), "t", None).end_ms, 60_000)

    def test_titles_fall_back_and_stay_within_the_limit(self) -> None:
        self.assertEqual(as_picked_decision(packet(10_000), "   ", None).title, "Untitled clip")
        self.assertEqual(len(as_picked_decision(packet(10_000), "x" * 300, None).title), 100)
        with self.assertRaises(ValueError):
            as_picked_decision(packet(10_000, words=False), "t", None)


class AsPickedStageTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.queue = MagicMock()
        self.queue.db.connection.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = {
            "title": "Kai Cenat Live"
        }
        patcher = patch("clip_factory.app.pipeline.stages.create_agent")
        self.create_agent = patcher.start()
        self.addCleanup(patcher.stop)

    def actions(
        self, metadata: dict[str, Any], context: dict[str, Any] | None = None
    ) -> StageActions:
        settings = SimpleNamespace(
            editorial_enabled=False,
            artifact_root=self.root / "artifacts",
            storage_limit_bytes=1 << 30,
        )
        claim = {
            "id": "job",
            "run_id": "run",
            "lease_token": "lease",
            "snapshot": {"model": "m"},
            "source_metadata": metadata,
            "context": {"packet_artifact_id": "p", **(context or {})},
        }
        actions = StageActions(self.queue, settings, claim, self.root / "work")  # type: ignore[arg-type]
        actions.components = ComponentConfig()
        actions.artifacts = Mock(packet=Mock(return_value=packet(37_000)))
        return actions

    def test_a_picked_moment_renders_as_picked_without_the_model(self) -> None:
        pick = {
            "origin": {"scan_id": "scan", "anchor_ms": 70_000},
            "video_link": {"start_ms": 45_000},
        }
        result, next_stage = self.actions(pick).select()
        self.assertEqual((next_stage, result["editorial_mode"]), ("render", "off"))
        self.assertEqual(result["decision"]["title"], "Kai Cenat Live")
        self.assertEqual(result["verdicts"][-1]["reason"], AS_PICKED_REASON)
        self.assertEqual(result["verdicts"][-1]["stage"], "as_picked")
        self.create_agent.assert_not_called()
        self.queue.reserve_invocation.assert_not_called()

    def test_live_moments_keep_waiting_for_the_editor(self) -> None:
        with self.assertRaises(EditorialDisabled):
            self.actions({"capture_context": {"session_id": "s"}}).select()

    def test_a_window_with_nothing_sampled_waits_for_the_editor(self) -> None:
        actions = self.actions({"origin": {"scan_id": "scan"}})
        actions.artifacts.packet.return_value = packet(37_000, words=False)
        with self.assertRaises(EditorialDisabled):
            actions.select()

    def test_a_clip_rendered_as_picked_skips_assessment(self) -> None:
        picked = self.actions({}, {"editorial_mode": "off"})
        self.assertEqual(
            (picked._stage_after_render(), picked._after_render()),
            (None, {"disposition": "ready_for_review"}),
        )
        edited = self.actions({})
        self.assertEqual((edited._stage_after_render(), edited._after_render()), ("assess", {}))


if __name__ == "__main__":
    unittest.main()

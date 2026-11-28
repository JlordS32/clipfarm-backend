import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from clip_factory.app.components import ComponentConfig
from clip_factory.app.pipeline.stages import StageActions
from clip_factory.features.editorial import Decision, EditorialDisabled, PreviewAssessment
from clip_factory.features.jobs import InvocationBudgetExhausted

STAGES = "clip_factory.app.pipeline.stages"


def decision(disposition: str, reason: str = "Clear reaction.") -> Decision:
    return Decision(
        packet_id="packet",
        disposition=disposition,  # type: ignore[arg-type]
        reason=reason,
        start_ms=1_000,
        end_ms=9_000,
        title="Title",
        caption="Caption",
        layout="fill",
        evidence_ids=[],
        concerns=["Short setup"],
    )


class EditorialStageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.queue = Mock(reserve_rerender=Mock(return_value=True))
        self.agent = Mock(executions=[{"call": 1}])
        patches = [
            patch(f"{STAGES}.create_agent", return_value=self.agent),
            patch(f"{STAGES}.validate_decision"),
            patch(f"{STAGES}.validate_assessment", return_value=None),
        ]
        self.create_agent, _, self.validate_assessment = (item.start() for item in patches)
        for item in patches:
            self.addCleanup(item.stop)
        self.addCleanup(self.folder.cleanup)

    def actions(
        self, context: dict[str, Any], *, enabled: bool = True, model: str = "m"
    ) -> StageActions:
        root = Path(self.folder.name)
        settings = SimpleNamespace(
            editorial_enabled=enabled, artifact_root=root / "artifacts", storage_limit_bytes=1 << 30
        )
        claim = {
            "id": "run",
            "lease_token": "lease",
            "context": context,
            "snapshot": {"model": model},
            # A live capture run: with the editor off it waits instead of rendering as picked.
            "source_metadata": {"capture_context": {"session_id": "s"}},
        }
        actions = StageActions(self.queue, settings, claim, root / "work")  # type: ignore[arg-type]
        actions.components = ComponentConfig()
        actions.artifacts = Mock(
            packet=Mock(return_value=Mock(packet_id="packet")), json=Mock(return_value="d" * 64)
        )
        return actions

    def test_a_kept_moment_goes_on_to_render_with_its_verdict(self) -> None:
        self.agent.select.return_value = decision("keep")
        result, next_stage = self.actions({"packet_artifact_id": "a"}).select()
        self.assertEqual((result["disposition"], next_stage), ("keep", "render"))
        self.assertEqual(result["verdicts"][-1]["outcome"], "keep")
        self.queue.reserve_invocation.assert_called_once()

    def test_a_skipped_moment_stops_with_its_reason(self) -> None:
        self.agent.select.return_value = decision("reject", "Routine driving.")
        result, next_stage = self.actions({"packet_artifact_id": "a"}).select()
        self.assertEqual((result["disposition"], next_stage), ("reject", None))
        self.assertEqual(result["verdicts"][-1]["reason"], "Routine driving.")

    def test_an_unsure_editor_still_renders_its_cut_for_the_owner_to_review(self) -> None:
        self.agent.select.return_value = decision("needs_review", "Static dialogue screen.")
        result, next_stage = self.actions({"packet_artifact_id": "a"}).select()
        self.assertEqual((result["disposition"], next_stage), ("needs_review", "render"))
        self.assertEqual(result["editorial_notice"], "editor_unsure")
        self.assertEqual(
            (result["decision"]["start_ms"], result["decision"]["reason"]),
            (1_000, "Static dialogue screen."),
        )

    def test_an_unsure_editor_without_a_usable_cut_falls_back_to_the_pick(self) -> None:
        self.agent.select.return_value = decision("needs_review", "Unclear.")
        actions = self.actions({"packet_artifact_id": "a"})
        picked = decision("keep").model_copy(update={"start_ms": 2_000, "reason": "As picked."})
        with (
            patch(f"{STAGES}.validate_decision", side_effect=[None, ValueError("no cut")]),
            patch.object(actions, "_as_picked", return_value={"decision": picked.model_dump()}),
        ):
            result, next_stage = actions.select()
        self.assertEqual(next_stage, "render")
        self.assertEqual(
            (
                result["decision"]["start_ms"],
                result["decision"]["disposition"],
                result["decision"]["reason"],
            ),
            (2_000, "needs_review", "Unclear."),
        )

    def test_a_clip_made_with_no_editor_never_calls_one_even_when_the_editor_is_on(self) -> None:
        actions = self.actions({"packet_artifact_id": "a"}, model="as-picked")
        # A pick made from a recording, not live capture, so it can render as picked.
        actions.claim["source_metadata"] = {}
        picked = {"decision": decision("keep").model_dump(), "disposition": "keep"}
        with patch.object(actions, "_as_picked", return_value=picked):
            self.assertEqual(actions.select(), (picked, "render"))
        with patch.object(actions, "_as_picked", return_value=None):
            result, next_stage = actions.select()
        self.assertEqual((result["disposition"], next_stage), ("needs_review", None))
        self.create_agent.assert_not_called()
        self.queue.reserve_invocation.assert_not_called()

    def test_an_exhausted_budget_asks_for_review_without_calling_the_model(self) -> None:
        self.queue.reserve_invocation.side_effect = InvocationBudgetExhausted("spent")
        result, next_stage = self.actions({"packet_artifact_id": "a"}).select()
        self.assertEqual(
            (result, next_stage),
            (
                {"disposition": "needs_review", "editorial_notice": "invocation_budget_exhausted"},
                None,
            ),
        )
        self.agent.select.assert_not_called()

    def test_editorial_switched_off_holds_live_moments_before_reserving(self) -> None:
        with self.assertRaises(EditorialDisabled):
            self.actions({"packet_artifact_id": "a"}, enabled=False).select()
        self.queue.reserve_invocation.assert_not_called()

    def assess_context(self) -> dict[str, Any]:
        return {"preview_packet_artifact_id": "p", "decision": decision("keep").model_dump()}

    def test_an_accepted_preview_is_ready_for_review(self) -> None:
        self.agent.assess.return_value = PreviewAssessment(
            packet_id="packet", outcome="accept", reason="Reads well.", replacement=None
        )
        result, next_stage = self.actions(self.assess_context()).assess()
        self.assertEqual((result["disposition"], next_stage), ("ready_for_review", None))
        self.assertEqual(result["verdicts"][-1]["stage"], "assess")

    def test_a_recut_renders_again_while_a_rerender_slot_is_free(self) -> None:
        replacement = decision("keep", "Tighter cut.")
        self.agent.assess.return_value = PreviewAssessment(
            packet_id="packet", outcome="revise", reason="Trim the start.", replacement=replacement
        )
        self.validate_assessment.return_value = replacement
        result, next_stage = self.actions(self.assess_context()).assess()
        self.assertEqual(next_stage, "render")
        self.assertEqual(result["decision"]["reason"], "Tighter cut.")

        self.queue.reserve_rerender.return_value = False
        result, next_stage = self.actions(self.assess_context()).assess()
        self.assertEqual((result["disposition"], next_stage), ("needs_review", None))

    def test_an_exhausted_budget_at_assessment_records_why(self) -> None:
        self.queue.reserve_invocation.side_effect = InvocationBudgetExhausted("spent")
        result, next_stage = self.actions(self.assess_context()).assess()
        self.assertEqual((result["disposition"], next_stage), ("needs_review", None))
        self.assertIn("budget exhausted", result["verdicts"][-1]["reason"])


if __name__ == "__main__":
    unittest.main()

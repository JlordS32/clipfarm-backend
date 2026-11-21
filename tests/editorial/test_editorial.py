import tempfile
import unittest

from pydantic import ValidationError

from clip_factory.features.editorial import CodexAgent, Decision, EvidencePacket, validate_decision


class DecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.packet = EvidencePacket(
            packet_id="source",
            duration_ms=30000,
            source_credit={},
            transcript=[{"id": "word-0", "text": "evidence"}],
            frames=[],
            candidates=[],
        )
        self.fields = {
            "packet_id": "source",
            "disposition": "keep",
            "reason": "observed event",
            "start_ms": 1000,
            "end_ms": 15000,
            "title": "Observed title",
            "caption": "Credit",
            "layout": "blur",
            "evidence_ids": ["word-0"],
            "concerns": [],
        }

    def test_invalid_bounds_and_provenance_cannot_render(self) -> None:
        for override in (
            {"end_ms": 31000},
            {"packet_id": "different"},
            {"evidence_ids": ["invented"]},
            {"start_ms": 20000},
            {"title": ""},
        ):
            with self.subTest(override=override), self.assertRaises(ValueError):
                validate_decision(Decision.model_validate(self.fields | override), self.packet)

    def test_settings_cannot_be_filter_or_shell_text(self) -> None:
        with self.assertRaises(ValidationError):
            Decision.model_validate(self.fields | {"layout": "blur;exec something"})

    def test_valid_rejection_does_not_require_an_edit(self) -> None:
        decision = Decision.model_validate(
            self.fields
            | {"disposition": "reject", "start_ms": 0, "end_ms": 0, "title": "", "evidence_ids": []}
        )
        validate_decision(decision, self.packet)

    def test_budget_exhaustion_does_not_launch_cli(self) -> None:
        agent = CodexAgent("configured-model", max_calls=0)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(RuntimeError):
            agent.select(self.packet, directory)
        self.assertEqual(agent.calls, 0)

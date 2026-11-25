import unittest

from pydantic import ValidationError

from clip_factory.features.clips.edit_contracts import ClipEditCommand, owner_edit_decision
from clip_factory.features.editorial import Decision, EvidencePacket

PACKET = EvidencePacket(
    packet_id="packet",
    duration_ms=30_000,
    source_credit={},
    frames=[],
    candidates=[],
    source_digest="a" * 64,
    transcript=[{"id": "word-0", "start_ms": 100, "end_ms": 900, "text": "no way"}],
)
BASE = Decision(
    packet_id="packet",
    disposition="keep",
    reason="Rendered as picked",
    start_ms=0,
    end_ms=30_000,
    title="Kai Cenat Live",
    caption="",
    layout="blur",
    evidence_ids=["word-0"],
    concerns=[],
)


class OwnerTitleTests(unittest.TestCase):
    def test_an_owner_title_replaces_the_clips_title(self) -> None:
        command = ClipEditCommand(expected_revision_id=1, title="Kai gets carried off mid-game")
        decision = owner_edit_decision(BASE, command, PACKET)
        self.assertEqual(decision.title, "Kai gets carried off mid-game")
        self.assertEqual((decision.start_ms, decision.end_ms), (0, 30_000))
        self.assertEqual(command.changes(), {"title": "Kai gets carried off mid-game"})

    def test_a_title_is_one_readable_line_within_the_limit(self) -> None:
        for title in ("", "   ", "two\nlines", "tab\there", "x" * 101):
            with self.subTest(title=title[:20]), self.assertRaises(ValidationError):
                ClipEditCommand(expected_revision_id=1, title=title)

    def test_leaving_the_title_out_keeps_it(self) -> None:
        decision = owner_edit_decision(
            BASE, ClipEditCommand(expected_revision_id=1, notes="Tighter"), PACKET
        )
        self.assertEqual(decision.title, "Kai Cenat Live")


if __name__ == "__main__":
    unittest.main()

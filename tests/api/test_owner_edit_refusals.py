import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from clip_factory.features.clips.edit_contracts import ClipEditCommand
from clip_factory.features.clips.edits import ClipEdits
from clip_factory.features.editorial import Decision, EvidencePacket
from clip_factory.features.imports import pipeline_snapshot
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.processing import Transcript, Word
from clip_factory.features.storage import FilesystemArtifactStore
from tests.support.postgres import IsolatedSchema, requires_postgres


@requires_postgres
class OwnerEditRefusalTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("owner_edits")
        self.addCleanup(schema.close)
        self.db = schema.db
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = FilesystemArtifactStore(self.root / "artifacts", 1 << 30)
        self.queue = JobQueue(self.db)
        self.edits = ClipEdits(self.db, self.store, QueuePolicy())
        self.run_id, self.revision, self.packet_id = self.seed_clip()

    def artifact(self, name: str, content: bytes, kind: str) -> dict:
        path = self.root / name
        path.write_bytes(content)
        return {"id": self.store.put_file(path), "size_bytes": len(content), "kind": kind}

    def seed_clip(self) -> tuple[str, int, str]:
        key = uuid4().hex
        source = self.artifact("source.mp4", b"source-" + key.encode(), "source")
        rendered = self.artifact("clip.mp4", b"clip-" + key.encode(), "video")
        run = self.queue.submit(
            key,
            {"media_artifact_id": source["id"], "artifacts": [source]},
            pipeline_snapshot("m"),
            "fixture",
            key,
        )
        transcript = Transcript(
            source_digest=source["id"],
            producer="fixture",
            words=[Word(start_ms=100, end_ms=900, text="Hi")],
        )
        packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=2000,
            source_credit={},
            frames=[],
            candidates=[],
            source_digest=source["id"],
            transcript=[{"id": "word-0", **transcript.words[0].model_dump()}],
        )
        evidence = self.artifact("packet.json", packet.model_dump_json().encode(), "json")
        words = self.artifact("transcript.json", transcript.model_dump_json().encode(), "json")
        prepare = self.queue.claim("prepare")
        assert prepare is not None
        self.queue.complete(
            prepare["id"],
            prepare["lease_token"],
            {"packet_artifact_id": evidence["id"], "transcript_artifact_id": words["id"]},
            [evidence, words],
            "render",
        )
        decision = Decision(
            packet_id="fixture",
            disposition="keep",
            reason="Fixture",
            start_ms=0,
            end_ms=1600,
            title="T",
            caption="C",
            layout="blur",
            evidence_ids=["word-0"],
            concerns=[],
        )
        render = self.queue.claim("render")
        assert render is not None
        self.queue.complete(
            render["id"],
            render["lease_token"],
            {
                "clip_artifact_id": rendered["id"],
                "technical": {},
                "decision": decision.model_dump(),
            },
            [rendered],
            None,
        )
        row = self.queue.get_run(run["id"])
        assert row is not None
        return run["id"], row["current_revision_id"], evidence["id"]

    def command(self, revision: int | None = None, notes: str = "Tighter") -> ClipEditCommand:
        return ClipEditCommand(expected_revision_id=revision or self.revision, notes=notes)

    def test_an_edit_needs_a_key_and_the_current_revision(self) -> None:
        with self.assertRaisesRegex(ValueError, "idempotency key"):
            self.edits.submit(self.run_id, "  ", self.command())
        with self.assertRaisesRegex(ValueError, "no longer current"):
            self.edits.submit(self.run_id, "stale", self.command(self.revision + 99))

    def test_a_reused_key_returns_the_same_edit_and_refuses_a_different_one(self) -> None:
        first = self.edits.submit(self.run_id, "edit", self.command())
        self.assertEqual(self.edits.submit(self.run_id, "edit", self.command())["id"], first["id"])
        with self.assertRaisesRegex(ValueError, "another edit"):
            self.edits.submit(self.run_id, "edit", self.command(notes="Different"))
        with self.assertRaisesRegex(ValueError, "pending work"):
            self.edits.submit(self.run_id, "second", self.command())

    def test_a_clip_webcam_box_renders_and_carries_into_later_edits(self) -> None:
        box = {"x": 0.7, "y": 0.05, "width": 0.25, "height": 0.3}
        self.assertEqual(self.edits.inspect(self.run_id)["webcam_box_scope"], None)
        with self.assertRaisesRegex(ValueError, "too small"):
            ClipEditCommand(
                expected_revision_id=self.revision,
                webcam_box={"x": 0.1, "y": 0.1, "width": 0.01, "height": 0.3},  # type: ignore[arg-type]
            )
        self.edits.submit(
            self.run_id,
            "box",
            ClipEditCommand.model_validate(
                {"expected_revision_id": self.revision, "webcam_box": box}
            ),
        )
        render = self.queue.claim("render-edit")
        assert render is not None
        self.assertEqual(render["owner_edit_webcam_box"], box)
        rendered = self.artifact("edited.mp4", b"edited", "video")
        self.queue.complete(
            render["id"],
            render["lease_token"],
            {
                "clip_artifact_id": rendered["id"],
                "technical": {},
                "decision": render["owner_edit_decision"],
            },
            [rendered],
            None,
        )
        details = self.edits.inspect(self.run_id)
        self.assertEqual((details["webcam_box"], details["webcam_box_scope"]), (box, "clip"))

        # A later edit that does not touch the box keeps this clip's box.
        self.edits.submit(self.run_id, "notes", self.command(details["current_revision_id"]))
        again = self.queue.claim("render-again")
        assert again is not None
        self.assertEqual(again["owner_edit_webcam_box"], box)

    def test_missing_clips_and_missing_evidence_are_reported(self) -> None:
        with self.assertRaises(LookupError):
            self.edits.inspect("missing-run")
        self.store.path_for(self.packet_id).unlink()
        details = self.edits.inspect(self.run_id)
        self.assertEqual((details["can_edit"], details["reason"]), (False, "source_unavailable"))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.edits.submit(self.run_id, "edit", self.command())


if __name__ == "__main__":
    unittest.main()

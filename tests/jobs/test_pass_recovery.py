import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.pipeline.stages import StageActions
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.clips import ClipGalleryFilters, ClipReviews
from clip_factory.features.editorial import Decision, EvidencePacket
from clip_factory.features.imports import pipeline_snapshot
from clip_factory.features.jobs import (
    InvocationBudgetExhausted,
    JobQueue,
    PassRecovery,
    QueuePolicy,
)
from clip_factory.features.storage import FilesystemArtifactStore, cleanup_artifacts
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

STAGES = "clip_factory.app.pipeline.stages"
MEDIA = "a" * 64
PACKET = "b" * 64
TRANSCRIPT = "c" * 64
CLIP = "d" * 64
PREVIEW = "e" * 64
OWNER_NOTE = "The joke at 0:42 is the clip."
PASS_REASON = "Fortnite lobby, streamer idle, no payoff."
CONCERNS = ["Lobby", "No payoff", "Weak reaction"]
WORD_ID = "word-0"
CUT_START_MS = 40_000
CUT_END_MS = 47_000


def artifact(digest: str, kind: str) -> dict[str, Any]:
    return {"id": digest, "size_bytes": 100, "kind": kind}


@requires_postgres
class PassRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("pass_recovery")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute("TRUNCATE streams,account_state RESTART IDENTITY CASCADE")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.settings = ServiceSettings(
            database_url=self.isolated.dsn,
            artifact_root=root / "artifacts",
            work_root=root / "work",
            font_root=root / "fonts",
            editorial_enabled=True,
            default_clip_layout="fill",
        )
        self.queue = JobQueue(self.db)
        self.packet = EvidencePacket(
            packet_id="fixture-packet",
            duration_ms=SOURCE_WINDOW_MAX_MS,
            source_credit={},
            transcript=[{"id": WORD_ID, "text": "no way", "start_ms": 42000, "end_ms": 43000}],
            frames=[],
            candidates=[],
        )

    def claim(self, stage: str) -> dict[str, Any]:
        job = self.queue.claim("pass-test-worker")
        assert job is not None
        self.assertEqual(job["stage"], stage)
        return job

    def finish(
        self,
        job: dict[str, Any],
        result: dict[str, Any],
        artifacts: list[dict[str, Any]],
        next_stage: str | None,
    ) -> None:
        self.assertTrue(
            self.queue.complete(job["id"], job["lease_token"], result, artifacts, next_stage)
        )

    def detail(self, run_id: str) -> dict[str, Any]:
        run = self.queue.get_run(run_id)
        assert run is not None
        return run

    def complete_pass(self) -> tuple[str, int]:
        run = self.queue.submit(
            "captured-moment",
            {
                "media_artifact_id": MEDIA,
                "artifacts": [artifact(MEDIA, "source")],
                "capture_context": {"session_id": "fixture-session"},
            },
            pipeline_snapshot(self.settings.default_model),
            "fixture-stream",
            "original-pass",
        )
        self.finish(
            self.claim("prepare"),
            {"packet_artifact_id": PACKET, "transcript_artifact_id": TRANSCRIPT},
            [artifact(PACKET, "json"), artifact(TRANSCRIPT, "json")],
            "select",
        )
        select = self.claim("select")
        self.queue.reserve_invocation(select["id"], select["lease_token"], "original-editor")
        self.finish(
            select,
            {"decision": {"disposition": "reject", "reason": PASS_REASON, "concerns": CONCERNS}},
            [],
            None,
        )
        return str(run["id"]), int(select["id"])

    def stage_actions(self, job: dict[str, Any]) -> StageActions:
        actions = StageActions(self.queue, self.settings, job, self.settings.work_root)
        actions.artifacts = Mock(
            packet=Mock(return_value=self.packet),
            load=Mock(return_value={"source_digest": MEDIA, "producer": "fixture", "words": []}),
            json=Mock(return_value=PREVIEW),
            put=Mock(return_value=CLIP),
            persist_packet=Mock(return_value=PREVIEW),
            registered=[],
        )
        return actions

    def render_for_review(self) -> Decision:
        job = self.claim("render")
        actions = self.stage_actions(job)
        actions.artifacts.registered.append(artifact(CLIP, "video"))
        with (
            patch(f"{STAGES}.create_agent") as agent,
            patch(f"{STAGES}.create_renderer"),
            patch(f"{STAGES}.validate_render", return_value=SimpleNamespace(duration_ms=7000)),
            patch(f"{STAGES}.render_preview", return_value=(Path("clip.mp4"), self.packet)),
        ):
            outcome = actions.execute()
        agent.assert_not_called()
        self.assertIsNone(outcome["next_stage"])
        self.finish(job, outcome["result"], outcome["artifacts"], outcome["next_stage"])
        return Decision.model_validate(outcome["result"]["decision"])

    def test_pass_has_a_separate_count_and_survives_completed_run_cleanup(self) -> None:
        run_id, pass_job = self.complete_pass()
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE runs SET updated_at=now()-interval '8 days' WHERE id=%s", (run_id,)
            )
        self.assertEqual(self.queue.run_counts(None), {"passed": 1})
        self.assertEqual(self.queue.list_runs(group="done"), [])
        self.assertEqual(
            self.queue.list_runs(group="passed")[0]["editorial"]["reason"], PASS_REASON
        )
        store = FilesystemArtifactStore(
            self.settings.artifact_root, self.settings.storage_limit_bytes
        )
        self.assertEqual(cleanup_artifacts(self.db, store, apply=True)["expired_runs"], [])
        run = self.detail(run_id)
        self.assertEqual(run["editorial"]["concerns"], CONCERNS)
        self.assertEqual(
            run["passed_moment"], {"source_artifact_id": MEDIA, "pass_job_id": pass_job}
        )

    def test_recovery_refuses_stale_passes_and_requires_retained_evidence(self) -> None:
        run_id, pass_job = self.complete_pass()
        with self.assertRaisesRegex(ValueError, "pass has changed"):
            self.queue.recover_pass(
                run_id, PassRecovery(action="make_clip", pass_job_id=pass_job + 1)
            )
        with self.db.connection() as connection:
            connection.execute(
                "DELETE FROM artifact_references WHERE run_id=%s AND artifact_id=%s",
                (run_id, TRANSCRIPT),
            )
        self.assertEqual(
            self.detail(run_id)["passed_moment"], {"source_artifact_id": MEDIA, "pass_job_id": None}
        )
        with self.assertRaisesRegex(ValueError, "recorded moment is unavailable"):
            self.queue.recover_pass(run_id, PassRecovery(action="make_clip", pass_job_id=pass_job))
        self.assertIsNone(self.queue.claim("nothing-queued"))

    def test_render_as_found_is_idempotent_and_goes_straight_to_review(self) -> None:
        run_id, pass_job = self.complete_pass()
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE runs SET created_at=now()-interval '2 days' WHERE id=%s", (run_id,)
            )
        command = PassRecovery(action="make_clip", pass_job_id=pass_job)
        with ThreadPoolExecutor(max_workers=2) as threads:
            requests = [threads.submit(self.queue.recover_pass, run_id, command) for _ in range(2)]
            self.assertEqual(
                [request.result()["state"] for request in requests], ["queued", "queued"]
            )
        decision = self.render_for_review()
        self.assertEqual((decision.start_ms, decision.end_ms), (0, SOURCE_WINDOW_MAX_MS))
        self.assertEqual(decision.layout, "fill")
        self.assertIn("editor’s pass", decision.reason)
        run = self.detail(run_id)
        self.assertEqual(run["editorial"]["reason"], PASS_REASON)
        self.assertEqual([job["stage"] for job in run["jobs"]], ["prepare", "select", "render"])
        self.assertEqual(len(run["invocations"]), 1)
        self.assertEqual(run["disposition"], "ready_for_review")
        self.assertIsNone(run["approved_revision_id"])
        review = ClipReviews(self.db).list_gallery(ClipGalleryFilters(status="review"))
        self.assertEqual([clip["run_id"] for clip in review], [run_id])
        self.assertIsNone(self.queue.claim("no-preview-assessment"))

    def test_ask_again_passes_the_note_to_one_editor_call(self) -> None:
        run_id, pass_job = self.complete_pass()
        command = PassRecovery(action="ask_again", pass_job_id=pass_job, note=OWNER_NOTE)
        self.queue.recover_pass(run_id, command)
        self.queue.recover_pass(run_id, command)
        job = self.claim("select")
        actions = self.stage_actions(job)
        keep = Decision(
            packet_id=self.packet.packet_id,
            disposition="keep",
            reason="The reaction pays off.",
            start_ms=CUT_START_MS,
            end_ms=CUT_END_MS,
            title="The joke lands",
            caption="",
            layout="blur",
            evidence_ids=[WORD_ID],
            concerns=[],
        )
        editor = Mock(select=Mock(return_value=keep), executions=[])
        with patch(f"{STAGES}.create_agent", return_value=editor) as create_agent:
            outcome = actions.execute()
        self.assertEqual(create_agent.call_args.kwargs["max_calls"], 1)
        editor.select.assert_called_once_with(
            self.packet, str(self.settings.work_root), owner_note=OWNER_NOTE
        )
        self.assertEqual(outcome["next_stage"], "render")
        self.finish(job, outcome["result"], outcome["artifacts"], outcome["next_stage"])
        decision = self.render_for_review()
        self.assertEqual((decision.start_ms, decision.end_ms), (CUT_START_MS, CUT_END_MS))
        run = self.detail(run_id)
        self.assertEqual(
            [verdict["outcome"] for verdict in run["editorial_history"]], ["reject", "keep"]
        )
        self.assertEqual(len(run["invocations"]), 2)
        self.assertEqual(run["disposition"], "ready_for_review")
        self.assertIsNone(self.queue.claim("no-second-editor-call"))

    def test_editor_reask_respects_the_original_moment_budget(self) -> None:
        run_id, pass_job = self.complete_pass()
        limited_queue = JobQueue(self.db, QueuePolicy(max_invocations_per_source=1))
        with self.assertRaisesRegex(ValueError, "No editor call"):
            limited_queue.recover_pass(
                run_id, PassRecovery(action="ask_again", pass_job_id=pass_job, note=OWNER_NOTE)
            )
        updated = limited_queue.recover_pass(
            run_id, PassRecovery(action="make_clip", pass_job_id=pass_job)
        )
        self.assertEqual(updated["state"], "queued")

    def test_reclaimed_reask_cannot_reserve_a_second_call_for_the_same_request(self) -> None:
        run_id, pass_job = self.complete_pass()
        self.queue.recover_pass(
            run_id, PassRecovery(action="ask_again", pass_job_id=pass_job, note=OWNER_NOTE)
        )
        job = self.claim("select")
        self.queue.reserve_invocation(job["id"], job["lease_token"], "first-request")
        self.assertTrue(
            self.queue.fail(job["id"], job["lease_token"], "retry", {}, retry_seconds=0)
        )
        retried = self.claim("select")
        self.assertEqual(retried["id"], job["id"])
        with self.assertRaisesRegex(InvocationBudgetExhausted, "already used its editor call"):
            self.queue.reserve_invocation(retried["id"], retried["lease_token"], "retry")
        self.assertEqual(
            [invocation["state"] for invocation in self.detail(run_id)["invocations"]],
            ["completed", "failed"],
        )

    def test_cancelling_unstarted_recovery_restores_pass_with_a_new_token(self) -> None:
        run_id, pass_job = self.complete_pass()
        old = PassRecovery(action="make_clip", pass_job_id=pass_job)
        self.queue.recover_pass(run_id, old)
        self.queue.cancel(run_id)

        restored = self.detail(run_id)
        self.assertEqual((restored["state"], restored["disposition"]), ("succeeded", "reject"))
        self.assertEqual(restored["editorial"]["reason"], PASS_REASON)
        new_pass_job = restored["passed_moment"]["pass_job_id"]
        self.assertNotEqual(new_pass_job, pass_job)
        self.assertEqual(self.queue.recover_pass(run_id, old)["state"], "succeeded")
        self.assertIsNone(self.queue.claim("cancelled-command-is-not-requeued"))

        self.queue.recover_pass(run_id, PassRecovery(action="make_clip", pass_job_id=new_pass_job))
        self.assertEqual(self.claim("render")["run_id"], run_id)

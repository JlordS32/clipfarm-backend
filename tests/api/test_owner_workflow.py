import shutil
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from clip_factory.app.api import create_app
from clip_factory.app.pipeline.stages import StageActions
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.editorial import Decision, EvidencePacket
from clip_factory.features.imports import pipeline_snapshot
from clip_factory.features.jobs import JobQueue
from clip_factory.features.processing import Transcript, Word, inspect_media
from clip_factory.features.storage import FilesystemArtifactStore, cleanup_artifacts
from tests.support.postgres import IsolatedSchema, requires_postgres

OWNER_TOKEN = "private-test-owner-" + "x" * 32


@requires_postgres
class OwnerWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("owner_workflow")
        self.addCleanup(schema.close)
        self.db = schema.db
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = ServiceSettings(
            database_url=schema.dsn,
            api_token=OWNER_TOKEN,
            artifact_root=self.root / "artifacts",
            work_root=self.root / "work",
        )
        self.store = FilesystemArtifactStore(
            self.settings.artifact_root, self.settings.storage_limit_bytes
        )
        self.queue = JobQueue(self.db)
        self.client = TestClient(create_app(self.settings, self.db))
        self.addCleanup(self.client.close)
        self.headers = {"Authorization": f"Bearer {OWNER_TOKEN}"}

    def _artifact(self, name: str, content: bytes, kind: str) -> dict:
        path = self.root / name
        path.write_bytes(content)
        return {"id": self.store.put_file(path), "size_bytes": len(content), "kind": kind}

    def _seed_clip(
        self, source: dict, rendered: dict, command_key: str | None = None
    ) -> tuple[str, int]:
        key = uuid4().hex
        run = self.queue.submit(
            key,
            {"media_artifact_id": source["id"], "artifacts": [source]},
            pipeline_snapshot("test-model"),
            "fixture",
            command_key or key,
        )
        decision = Decision(
            packet_id="owner-fixture",
            disposition="keep",
            reason="Fixture",
            start_ms=0,
            end_ms=1600,
            title="Original title",
            caption="Original caption",
            layout="blur",
            evidence_ids=["word-0"],
            concerns=[],
        )
        transcript = Transcript(
            source_digest=source["id"],
            producer="fixture",
            words=[Word(start_ms=100, end_ms=1000, text="Old caption")],
        )
        packet = EvidencePacket(
            packet_id=decision.packet_id,
            duration_ms=2000,
            source_credit={},
            transcript=[{"id": "word-0", **transcript.words[0].model_dump()}],
            frames=[],
            candidates=[],
            source_digest=source["id"],
        )
        evidence = self._artifact(f"{key}-packet.json", packet.model_dump_json().encode(), "json")
        transcript_file = self._artifact(
            f"{key}-transcript.json", transcript.model_dump_json().encode(), "json"
        )
        prepare = self.queue.claim("prepare")
        assert prepare is not None
        self.assertTrue(
            self.queue.complete(
                prepare["id"],
                prepare["lease_token"],
                {
                    "packet_artifact_id": evidence["id"],
                    "transcript_artifact_id": transcript_file["id"],
                },
                [evidence, transcript_file],
                "render",
            )
        )
        render = self.queue.claim("original-render")
        assert render is not None
        self.assertTrue(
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
        )
        row = self.queue.get_run(run["id"])
        assert row is not None
        return run["id"], row["current_revision_id"]

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Requires FFmpeg")
    def test_owner_edit_preserves_old_version_until_native_render_succeeds(self) -> None:
        source_path = self.root / "source.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=blue:s=160x90:r=15:d=2",
                "-f",
                "lavfi",
                "-i",
                "sine=d=2",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                str(source_path),
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        source = self._artifact("source-copy.mp4", source_path.read_bytes(), "source")
        previous = self._artifact("preview.mp4", b"prior preview", "video")
        run_id, base_revision = self._seed_clip(source, previous)
        clip_path = f"/v1/clips/{run_id}"
        edit_path = f"{clip_path}/edits"
        self.assertEqual(self.client.get(edit_path).status_code, 401)
        reviewed = self.client.post(
            f"{clip_path}/reviews",
            headers=self.headers,
            json={"expected_revision_id": base_revision, "action": "approve"},
        )
        self.assertEqual(reviewed.status_code, 200)
        initial = self.client.get(edit_path, headers=self.headers).json()
        self.assertEqual(initial["allowed_layouts"], ["blur", "fill"])
        self.assertEqual(initial["captions"][0]["text"], "Old caption")
        edit = {
            "expected_revision_id": base_revision,
            "start_ms": 200,
            "end_ms": 1200,
            "layout": "fill",
            "caption": "Post text",
            "captions": [{"start_ms": 200, "end_ms": 1050, "text": "New {caption} \\ café"}],
            "notes": "Shorten the intro",
        }

        def submit(key: str, changes: dict = edit):
            return self.client.post(
                edit_path, headers={**self.headers, "Idempotency-Key": key}, json=changes
            )

        self.assertEqual(submit("bad", {**edit, "layout": "react"}).status_code, 409)
        response = submit("edit")
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(submit("edit").json()["id"], response.json()["id"])
        self.assertEqual(submit("other").status_code, 409)
        attempt = self.queue.claim("failed-owner-edit")
        assert attempt is not None
        self.assertTrue(self.queue.fail(attempt["id"], attempt["lease_token"], "failed", {}))
        failed_clip = self.client.get(clip_path, headers=self.headers).json()
        self.assertEqual(failed_clip["current_revision_id"], base_revision)
        self.assertEqual(failed_clip["approved_revision_id"], base_revision)
        self.assertEqual(
            self.client.get(f"/v1/artifacts/{previous['id']}", headers=self.headers).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/v1/jobs/{run_id}/retry", headers=self.headers).status_code, 200
        )
        claim = self.queue.claim("native-owner-edit")
        assert claim is not None
        workspace = self.root / "edit-attempt"
        workspace.mkdir()
        outcome = StageActions(self.queue, self.settings, claim, workspace).execute()
        self.assertIsNone(outcome["next_stage"])
        self.assertTrue(
            self.queue.complete(
                claim["id"],
                claim["lease_token"],
                outcome["result"],
                outcome["artifacts"],
                outcome["next_stage"],
            )
        )
        updated = self.client.get(clip_path, headers=self.headers).json()
        self.assertNotEqual(updated["current_revision_id"], base_revision)
        self.assertIsNone(updated["approved_revision_id"])
        self.assertEqual(len(updated["revisions"]), 2)
        new = updated["revisions"][-1]
        self.assertEqual(new["decision"]["layout"], "fill")
        self.assertEqual(new["decision"]["caption"], "Post text")
        self.assertLess(
            abs(inspect_media(self.store.path_for(new["artifact_id"])).duration_ms - 1000), 100
        )
        self.assertEqual(submit("late").status_code, 409)
        self.assertEqual(self.queue.get_run(run_id)["invocations"], [])
        details = self.client.get(edit_path, headers=self.headers).json()
        self.assertEqual(details["requests"][0]["changes"]["notes"], "Shorten the intro")
        self.assertEqual(details["captions"], edit["captions"])

    def test_clip_delete_reclaims_media_and_preserves_shared_source(self) -> None:
        source = self._artifact("shared.mp4", b"shared source", "source")
        video = self._artifact("render.mp4", b"rendered clip", "video")
        first, _ = self._seed_clip(source, video)
        second, _ = self._seed_clip(source, video)
        storage = self.client.get("/v1/storage", headers=self.headers).json()
        self.assertEqual(storage["limit_bytes"], self.settings.storage_limit_bytes)
        before = storage["used_bytes"]
        with self.db.connection() as connection:
            connection.execute("UPDATE runs SET state='failed' WHERE id=%s", (first,))
        refused = self.client.delete(f"/v1/clips/{first}", headers=self.headers)
        self.assertEqual(refused.status_code, 409)
        self.client.post("/v1/archive", json={"run_ids": [first]}, headers=self.headers)
        response = self.client.delete(f"/v1/clips/{first}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["reclaimed_bytes"], 0)
        self.assertEqual(
            self.client.get(f"/v1/clips/{first}", headers=self.headers).status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/v1/jobs/{first}", headers=self.headers).status_code, 200
        )
        self.assertEqual(
            self.client.post(f"/v1/jobs/{first}/retry", headers=self.headers).status_code, 409
        )
        self.assertTrue(self.store.path_for(video["id"]).exists())
        self.client.post("/v1/archive", json={"run_ids": [second]}, headers=self.headers)
        response = self.client.delete(f"/v1/clips/{second}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["reclaimed_bytes"], video["size_bytes"])
        self.assertTrue(self.store.path_for(source["id"]).exists())
        self.assertEqual(
            self.client.get("/v1/storage", headers=self.headers).json()["used_bytes"],
            before - video["size_bytes"],
        )
        self.assertEqual(
            self.client.delete(f"/v1/clips/{second}", headers=self.headers).json()[
                "reclaimed_bytes"
            ],
            0,
        )

    def test_recording_deletion_blocks_active_work(self) -> None:
        scan = self.client.post(
            "/v1/scans",
            headers={**self.headers, "Idempotency-Key": "scan"},
            json={"url": "https://www.youtube.com/watch?v=ABCDEFGHIJK", "model": "test-model"},
        ).json()
        scan_path = f"/v1/scans/{scan['id']}"
        self.assertEqual(self.client.delete(scan_path, headers=self.headers).status_code, 409)
        self.assertEqual(
            self.client.post(f"{scan_path}/cancel", headers=self.headers).status_code, 200
        )
        self.assertEqual(self.client.delete(scan_path, headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get(scan_path, headers=self.headers).status_code, 404)
        self.assertEqual(self.client.get("/v1/scans", headers=self.headers).json(), [])

    def test_clear_clips_limits_the_range_and_preserves_shared_files_and_active_work(self) -> None:
        path = "/v1/storage/clips/clear"
        source = self._artifact("source.mp4", b"source", "source")
        shared = self._artifact("shared.mp4", b"shared render", "video")
        unique = self._artifact("recent.mp4", b"recent render", "video")
        recent, _ = self._seed_clip(source, unique)
        shared_recent, _ = self._seed_clip(source, shared)
        old, old_revision = self._seed_clip(source, shared)
        active, _ = self._seed_clip(source, shared)
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE clip_revisions SET created_at=%s WHERE id=%s",
                (datetime.now(UTC) - timedelta(days=8), old_revision),
            )
            connection.execute("UPDATE runs SET state='queued' WHERE id=%s", (active,))

        start = (datetime.now(UTC) - timedelta(days=7)).isoformat()
        self.assertEqual(self.client.get(path, params={"rendered_from": start}).status_code, 401)
        preview = self.client.get(path, params={"rendered_from": start}, headers=self.headers)
        self.assertEqual(preview.status_code, 200, preview.text)
        data = preview.json()
        self.assertEqual((data["clips"], data["skipped_clips"]), (2, 1))
        command = {
            "rendered_from": start,
            "rendered_before": data["rendered_before"],
            "selection": data["selection"],
        }
        self.assertEqual(self.client.post(path, json=command).status_code, 401)

        cleared = self.client.post(path, json=command, headers=self.headers)
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertEqual(
            cleared.json(),
            {
                "deleted_clips": 2,
                "skipped_clips": 1,
                "reclaimed_bytes": unique["size_bytes"],
                "reclaimed_artifacts": 1,
                "deferred_artifacts": 0,
            },
        )
        for run_id in (recent, shared_recent):
            self.assertEqual(
                self.client.get(f"/v1/clips/{run_id}", headers=self.headers).status_code, 404
            )
            self.assertEqual(
                self.client.get(f"/v1/jobs/{run_id}", headers=self.headers).status_code, 200
            )
        for run_id in (old, active):
            self.assertEqual(
                self.client.get(f"/v1/clips/{run_id}", headers=self.headers).status_code, 200
            )
        self.assertFalse(self.store.path_for(unique["id"]).exists())
        self.assertTrue(self.store.path_for(shared["id"]).exists())
        self.assertTrue(self.store.path_for(source["id"]).exists())

        full = self.client.get(path, headers=self.headers).json()
        self.assertEqual((full["clips"], full["skipped_clips"]), (1, 1))
        result = self.client.post(
            path,
            json={
                "rendered_before": full["rendered_before"],
                "selection": full["selection"],
            },
            headers=self.headers,
        )
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["deleted_clips"], 1)
        self.assertTrue(self.store.path_for(shared["id"]).exists())

    def test_clear_clips_rejects_a_changed_preview(self) -> None:
        path = "/v1/storage/clips/clear"
        source = self._artifact("source.mp4", b"source", "source")
        video = self._artifact("render.mp4", b"render", "video")
        run, revision = self._seed_clip(source, video)
        preview = self.client.get(path, headers=self.headers).json()
        with self.db.connection() as connection:
            new = connection.execute(
                "INSERT INTO clip_revisions(run_id,revision,artifact_id,decision,technical,created_at) "
                "SELECT run_id,revision+1,artifact_id,decision,technical,created_at FROM clip_revisions WHERE id=%s "
                "RETURNING id",
                (revision,),
            ).fetchone()
            assert new is not None
            connection.execute(
                "UPDATE runs SET current_revision_id=%s WHERE id=%s", (new["id"], run)
            )

        stale = self.client.post(
            path,
            json={
                "rendered_before": preview["rendered_before"],
                "selection": preview["selection"],
            },
            headers=self.headers,
        )
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.client.get(f"/v1/clips/{run}", headers=self.headers).status_code, 200)
        self.assertTrue(self.store.path_for(video["id"]).exists())

    def test_recording_delete_preserves_shared_run_until_last_recording_is_removed(self) -> None:
        source = self._artifact("recording.mp4", b"recording source", "source")
        video = self._artifact("clip.mp4", b"recording clip", "video")
        scan_ids = ["first-scan", "second-scan"]
        candidate_ids = []
        with self.db.connection() as connection:
            for scan_id in scan_ids:
                connection.execute(
                    "INSERT INTO recording_scans (id,idempotency_key,url,model,state,detector,max_candidates) "
                    "VALUES (%s,%s,'https://www.youtube.com/watch?v=ABCDEFGHIJK','fixture','ready','{}',10)",
                    (scan_id, scan_id),
                )
                row = connection.execute(
                    "INSERT INTO scan_candidates (scan_id,start_ms,end_ms,anchor_ms,strength,evidence,"
                    "preview_url,state,picked_at) VALUES "
                    "(%s,0,1000,500,1,'{}','https://example.com','queued',now()) RETURNING id",
                    (scan_id,),
                ).fetchone()
                assert row is not None
                candidate_ids.append(row["id"])
        run_id, _ = self._seed_clip(source, video, f"scan:{scan_ids[0]}:{candidate_ids[0]}")
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO submission_commands (idempotency_key,run_id) VALUES (%s,%s)",
                (f"scan:{scan_ids[1]}:{candidate_ids[1]}", run_id),
            )
            connection.execute("UPDATE scan_candidates SET run_id=%s", (run_id,))
        first = self.client.delete(f"/v1/scans/{scan_ids[0]}", headers=self.headers)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["run_ids"], [])
        self.assertEqual(
            self.client.get(f"/v1/clips/{run_id}", headers=self.headers).status_code, 200
        )
        second = self.client.delete(f"/v1/scans/{scan_ids[1]}", headers=self.headers)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["run_ids"], [run_id])
        self.assertEqual(
            self.client.get(f"/v1/jobs/{run_id}", headers=self.headers).status_code, 404
        )
        self.assertFalse(self.store.path_for(video["id"]).exists())
        self.assertFalse(self.store.path_for(source["id"]).exists())
        figures = self.client.get("/v1/quality", headers=self.headers).json()
        self.assertEqual(
            (figures["recordings"], figures["picked_candidates"], figures["clips"]), (2, 2, 1)
        )

    def test_reclamation_waits_for_an_active_publisher(self) -> None:
        source = self._artifact("source.mp4", b"source", "source")
        video = self._artifact("render.mp4", b"render", "video")
        first, _ = self._seed_clip(source, video)
        self.queue.submit("active", {}, {}, "fixture", "active")
        claim = self.queue.claim("active-publisher")
        assert claim is not None
        self.client.post("/v1/archive", json={"run_ids": [first]}, headers=self.headers)
        result = self.client.delete(f"/v1/clips/{first}", headers=self.headers).json()
        self.assertEqual(result["deferred_artifacts"], 1)
        self.assertTrue(self.store.path_for(video["id"]).exists())
        artifact = self.client.get(f"/v1/artifacts/{video['id']}", headers=self.headers)
        self.assertEqual(artifact.status_code, 404)
        self.queue.cancel(claim["run_id"])
        self.assertIn(video["id"], cleanup_artifacts(self.db, self.store, apply=True)["artifacts"])
        self.assertFalse(self.store.path_for(video["id"]).exists())

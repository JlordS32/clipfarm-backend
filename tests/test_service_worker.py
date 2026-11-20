import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker import worker_once
from clip_factory.features.editorial import Decision, EvidencePacket
from clip_factory.features.imports import SourceCredit, SourceRegistrar
from clip_factory.features.jobs import JobQueue
from clip_factory.features.processing import Transcript, Word
from clip_factory.features.storage import (
    FilesystemArtifactStore,
    RetentionPolicy,
    cleanup_artifacts,
)
from clip_factory.infrastructure.database import Database


@unittest.skipUnless(os.getenv("CLIPFARM_TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class ServiceWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        dsn = os.environ["CLIPFARM_TEST_DATABASE_URL"]
        cls.schema = "worker_test_" + uuid4().hex
        with psycopg.connect(dsn) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.dsn = make_conninfo(dsn, options=f"-csearch_path={cls.schema}")
        cls.db = Database(cls.dsn)
        cls.db.migrate()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        with psycopg.connect(os.environ["CLIPFARM_TEST_DATABASE_URL"]) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute("TRUNCATE streams,artifacts,account_state RESTART IDENTITY CASCADE")
            connection.execute("INSERT INTO account_state(id) VALUES(1)")

    def test_native_worker_renders_registered_revision_without_model_calls(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            settings = ServiceSettings(
                database_url=self.dsn,
                artifact_root=directory / "store",
                work_root=directory / "work",
                heartbeat_seconds=0.1,
            )
            store = FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes)
            video = directory / "source.mp4"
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
                    str(video),
                ],
                check=True,
                capture_output=True,
                timeout=30,
            )
            queue = JobQueue(self.db)
            run = SourceRegistrar(queue, store, settings.work_root).submit_file(
                video,
                SourceCredit("fixture", "https://example.com/source"),
                "fixture-model",
                "fixture",
            )
            packet = EvidencePacket(
                packet_id=run["source_id"],
                duration_ms=1000,
                source_credit={},
                frames=[],
                candidates=[],
                transcript=[{"id": "word-0", "text": "fixture", "start_ms": 0, "end_ms": 900}],
            )
            transcript = Transcript(
                source_digest=run["source_metadata"]["media_artifact_id"],
                producer="fixture",
                words=[Word(text="fixture", start_ms=0, end_ms=900)],
            )
            artifacts = []
            ids = []
            for name, data in [
                ("packet", packet.model_dump()),
                ("transcript", transcript.model_dump()),
            ]:
                path = directory / (name + ".json")
                path.write_text(json.dumps(data))
                identifier = store.put_file(path)
                ids.append(identifier)
                artifacts.append(
                    {"id": identifier, "size_bytes": path.stat().st_size, "kind": "json"}
                )
            job = queue.claim("fixture")
            assert job is not None
            queue.complete(
                job["id"],
                job["lease_token"],
                {"packet_artifact_id": ids[0], "transcript_artifact_id": ids[1]},
                artifacts,
                "select",
            )
            job = queue.claim("fixture")
            assert job is not None
            decision = Decision(
                packet_id=packet.packet_id,
                disposition="keep",
                reason="test fixture",
                start_ms=0,
                end_ms=1000,
                title="Synthetic worker test",
                caption="",
                layout="blur",
                evidence_ids=["word-0"],
                concerns=[],
            )
            queue.complete(
                job["id"], job["lease_token"], {"decision": decision.model_dump()}, [], "render"
            )
            self.assertTrue(worker_once(queue, settings, "native-worker"))
            current = queue.get_run(run["id"])
            assert current is not None
            self.assertEqual(current["state"], "queued")
            self.assertIsNotNone(current["current_revision_id"])
            self.assertTrue(store.path_for(current["context"]["clip_artifact_id"]).is_file())
            self.assertTrue(worker_once(queue, settings, "native-worker"))
            current = queue.get_run(run["id"])
            assert current is not None
            self.assertEqual(current["state"], "blocked")
            self.assertEqual(current["invocations"], [])

    def test_retention_protects_active_sources_and_preserves_unknown_files_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            store = FilesystemArtifactStore(directory / "store", 1000000)
            queue = JobQueue(self.db)
            registrar = SourceRegistrar(
                queue, store, directory / "work", storage_limit_bytes=1000000
            )
            pending = directory / "pending"
            pending.write_bytes(b"pending source")
            active = registrar.submit_file(
                pending, SourceCredit("fixture", "https://example.com/a"), "fixture", "active"
            )
            old = directory / "old"
            old.write_bytes(b"old source")
            expired = registrar.submit_file(
                old, SourceCredit("fixture", "https://example.com/b"), "fixture", "old"
            )
            with self.db.connection() as connection:
                connection.execute(
                    "UPDATE runs SET state='failed',updated_at=now()-interval '8 days' WHERE id=%s",
                    (expired["id"],),
                )
                connection.execute(
                    "UPDATE jobs SET status='failed' WHERE run_id=%s", (expired["id"],)
                )
            orphan = directory / "orphan"
            orphan.write_bytes(b"unknown legacy data")
            orphan_id = store.put_file(orphan)
            policy = RetentionPolicy(orphan_seconds=0)
            preview = cleanup_artifacts(self.db, store, policy=policy)
            self.assertIn(expired["id"], preview["expired_runs"])
            self.assertTrue(
                store.path_for(expired["source_metadata"]["media_artifact_id"]).is_file()
            )
            cleanup_artifacts(self.db, store, apply=True, policy=policy)
            self.assertTrue(
                store.path_for(active["source_metadata"]["media_artifact_id"]).is_file()
            )
            self.assertFalse(
                store.path_for(expired["source_metadata"]["media_artifact_id"]).exists()
            )
            self.assertTrue(store.path_for(orphan_id).is_file())
            self.assertIsNone(queue.get_artifact(expired["source_metadata"]["media_artifact_id"]))


class StorageBudgetTests(unittest.TestCase):
    def test_full_store_deduplicates_existing_bytes_and_rejects_growth(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            store = FilesystemArtifactStore(directory / "store", 4)
            source = directory / "source"
            source.write_bytes(b"four")
            identifier = store.put_file(source)
            self.assertEqual(store.put_file(source), identifier)
            source.write_bytes(b"other")
            with self.assertRaises(ValueError):
                store.put_file(source)
            self.assertEqual(store.path_for(identifier).read_bytes(), b"four")

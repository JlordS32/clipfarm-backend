import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from native_stage_fixture import LEASE_SECONDS, ProcessProbe
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.infrastructure.database import Database

TEST_DSN_ENV = "CLIPFARM_TEST_DATABASE_URL"
WHISPER_OPT_IN = "CLIPFARM_TEST_WHISPER"
CHECKPOINT_SECONDS = 90
RESTART_SECONDS = 180
EXIT_SECONDS = 15
RECLAIM_SECONDS = 10
POLL_SECONDS = 0.02
STORE_LIMIT_BYTES = 1_000_000_000
CPU_CHECKPOINT_SECONDS = 0.1
MODEL_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")


@unittest.skipUnless(
    sys.platform == "win32" and os.getenv(TEST_DSN_ENV),
    "Requires native Windows and disposable PostgreSQL",
)
class NativeProcessingRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base_dsn = os.environ[TEST_DSN_ENV]
        cls.schema = "native_processing_" + uuid4().hex
        with psycopg.connect(cls.base_dsn) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(cls.schema)))
        cls.dsn = make_conninfo(cls.base_dsn, options=f"-csearch_path={cls.schema}")
        cls.db = Database(cls.dsn)
        cls.db.migrate()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.db.close()
        with psycopg.connect(cls.base_dsn) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(cls.schema)))

    def setUp(self) -> None:
        if not shutil.which("ffmpeg"):
            self.skipTest("Installed FFmpeg is required; the test never installs tools")
        with self.db.connection() as connection:
            connection.execute("TRUNCATE streams,artifacts,account_state RESTART IDENTITY CASCADE")
            connection.execute("INSERT INTO account_state(id) VALUES(1)")

    def supervisor(self, directory: Path, mode: str, cache: Path | None) -> subprocess.Popen[Any]:
        environment = dict(os.environ)
        environment.pop("CLIPFARM_API_TOKEN", None)
        environment.pop("CLIPFARM_NATIVE_RECOVERY_STAGE", None)
        environment.update(
            {
                TEST_DSN_ENV: self.dsn,
                "CLIPFARM_NATIVE_CHECKPOINT_ROOT": str(directory),
                "CLIPFARM_NATIVE_RECOVERY_MODE": mode,
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
                "OMP_NUM_THREADS": "2",
            }
        )
        if cache is not None:
            environment["CLIPFARM_NATIVE_WHISPER_CACHE"] = str(cache)
        instrumentation = directory / "instrumentation"
        instrumentation.mkdir(exist_ok=True)
        (instrumentation / "sitecustomize.py").write_text(
            "import os\n"
            "if os.environ.get('CLIPFARM_NATIVE_RECOVERY_STAGE') == '1':\n"
            "    from native_stage_fixture import install\n"
            "    install()\n",
            encoding="utf-8",
        )
        paths = [str(instrumentation), str(Path(__file__).parent.resolve())]
        if environment.get("PYTHONPATH"):
            paths.append(environment["PYTHONPATH"])
        environment["PYTHONPATH"] = os.pathsep.join(paths)
        log = (directory / f"supervisor-{mode}.log").open("w", encoding="utf-8")
        self.addCleanup(log.close)
        process = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).with_name("native_stage_fixture.py")),
                str(directory),
            ],
            env=environment,
            stdout=log,
            stderr=log,
        )
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process: subprocess.Popen[Any]) -> None:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=EXIT_SECONDS)

    def checkpoint(self, directory: Path, supervisor: subprocess.Popen[Any]) -> dict[str, Any]:
        deadline = time.monotonic() + CHECKPOINT_SECONDS
        path = directory / "checkpoint.json"
        while not path.exists():
            self.assertIsNone(
                supervisor.poll(), "Native stage exited before a measured native-work checkpoint"
            )
            self.assertLess(time.monotonic(), deadline, "No native-work checkpoint within deadline")
            time.sleep(POLL_SECONDS)
        return json.loads(path.read_text(encoding="utf-8"))

    def run_crash_case(
        self, source: Path, directory: Path, kind: str, cache: Path | None = None
    ) -> None:
        started = time.monotonic()
        store = FilesystemArtifactStore(directory / "store", STORE_LIMIT_BYTES)
        artifact_id = store.put_file(source)
        source_size = source.stat().st_size
        metadata = {
            "media_artifact_id": artifact_id,
            "credit": {
                "creator": "IShowSpeed" if kind == "whisper" else "native recovery fixture",
                "original_url": "https://www.youtube.com/watch?v=iatsOnNoLiI"
                if kind == "whisper"
                else "https://example.com/recovery",
            },
            "artifacts": [{"id": artifact_id, "size_bytes": source_size, "kind": "source"}],
        }
        snapshot = {"native_case": kind, "version": "native-recovery-v1"}
        queue = JobQueue(self.db, QueuePolicy(lease_seconds=LEASE_SECONDS))
        run = queue.submit("native-" + kind, metadata, snapshot, "fixture", str(uuid4()))
        if kind == "ffmpeg":
            for next_stage in ("select", "render"):
                setup = queue.claim("setup-without-model-calls")
                assert setup is not None
                self.assertTrue(
                    queue.complete(setup["id"], setup["lease_token"], {}, [], next_stage)
                )

        supervisor = self.supervisor(directory, "interrupt", cache)
        checkpoint = self.checkpoint(directory, supervisor)
        stage = ProcessProbe(checkpoint["stage_pid"])
        native = ProcessProbe(checkpoint["native_pid"])
        self.addCleanup(stage.close)
        self.addCleanup(native.close)
        self.addCleanup(stage.terminate)
        self.addCleanup(native.terminate)
        self.assertTrue(stage.alive())
        self.assertTrue(native.alive())
        if kind == "ffmpeg":
            self.assertEqual(checkpoint["kind"], "ffmpeg_encoding")
            self.assertGreater(checkpoint["encoded_frames"], 0)
            self.assertGreaterEqual(checkpoint["cpu_seconds"], CPU_CHECKPOINT_SECONDS)
            self.assertNotEqual(checkpoint["native_pid"], checkpoint["stage_pid"])
        else:
            active = json.loads((directory / "inference-active.json").read_text())
            self.assertEqual(active["call_id"], checkpoint["call_id"])
            self.assertFalse(active["method_returned"])
            self.assertEqual(checkpoint["kind"], "ctranslate2_generate_in_flight")
            self.assertGreaterEqual(
                checkpoint["cpu_seconds_since_call_entry"], CPU_CHECKPOINT_SECONDS
            )

        old_claim = json.loads((directory / "claim.json").read_text(encoding="utf-8"))
        supervisor.kill()
        supervisor.wait(timeout=EXIT_SECONDS)
        self.assertTrue(
            stage.wait(EXIT_SECONDS), "Actual stage interpreter survived supervisor hard kill"
        )
        self.assertTrue(
            native.wait(EXIT_SECONDS), "Native FFmpeg process survived supervisor hard kill"
        )
        self.assertEqual(store.path_for(artifact_id).stat().st_size, source_size)
        interrupted = queue.get_run(run["id"])
        assert interrupted is not None
        self.assertEqual(interrupted["source_metadata"], metadata)
        self.assertIsNone(interrupted["current_revision_id"])
        self.assertNotIn("recovered_artifact_id", interrupted["context"])
        self.assertEqual([item["id"] for item in queue.list_artifacts(run["id"])], [artifact_id])

        deadline = time.monotonic() + RECLAIM_SECONDS
        recovered = None
        while recovered is None and time.monotonic() < deadline:
            recovered = queue.claim("recovery-fence-check")
            if recovered is None:
                time.sleep(POLL_SECONDS)
        assert recovered is not None
        self.assertEqual(recovered["id"], old_claim["id"])
        self.assertEqual(recovered["attempts"], 2)
        self.assertNotEqual(recovered["lease_token"], old_claim["lease_token"])
        self.assertEqual(recovered["snapshot"], snapshot)
        self.assertFalse(queue.complete(old_claim["id"], old_claim["lease_token"], {}, [], None))
        queue.fail(
            recovered["id"],
            recovered["lease_token"],
            "retry",
            {"reason": "restart native adapter"},
            retry_seconds=0,
        )
        restarted = self.supervisor(directory, "recover", cache)
        restarted.wait(timeout=RESTART_SECONDS)
        self.assertEqual(
            restarted.returncode, 0, "Restarted native adapter did not complete cleanly"
        )
        completed = queue.get_run(run["id"])
        assert completed is not None
        self.assertEqual(completed["state"], "succeeded")
        self.assertEqual(completed["jobs"][-1]["attempts"], 3)
        self.assertEqual(completed["invocations"], [])
        self.assertEqual(completed["source_metadata"], metadata)
        self.assertEqual(store.path_for(artifact_id).read_bytes(), source.read_bytes())
        output_id = completed["context"]["recovered_artifact_id"]
        self.assertIsNotNone(queue.get_artifact(output_id))
        self.assertTrue(store.path_for(output_id).is_file())
        if kind == "whisper":
            transcript = json.loads(store.path_for(output_id).read_text(encoding="utf-8"))
            self.assertTrue(transcript["words"], "Restarted real Whisper produced no speech words")
            self.assertEqual(transcript["source_digest"], artifact_id)
        print(
            json.dumps(
                {
                    "native_recovery": kind,
                    "checkpoint": checkpoint,
                    "bounded_wall_seconds": round(time.monotonic() - started, 3),
                }
            )
        )

    def test_real_ffmpeg_encoder_interruption_reclaims_and_rerenders(self) -> None:
        root = self.enterContext(tempfile.TemporaryDirectory())
        directory = Path(root)
        source = directory / "source.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=320x180:rate=10",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=16000",
                "-t",
                "12",
                "-c:v",
                "libx264",
                "-c:a",
                "aac",
                str(source),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
        self.run_crash_case(source, directory, "ffmpeg")

    @unittest.skipUnless(
        os.getenv(WHISPER_OPT_IN, "").lower() == "true", "Explicit cached-Whisper opt-in required"
    )
    def test_real_cached_whisper_cpu_inference_interruption_reclaims_and_transcribes(self) -> None:
        cache_root = (
            Path.home() / ".cache/huggingface/hub/models--Systran--faster-whisper-small/snapshots"
        )
        snapshots = [
            path
            for path in cache_root.glob("*")
            if all((path / name).is_file() for name in MODEL_FILES)
        ]
        if not snapshots:
            self.skipTest("Local small Whisper weights are missing; downloads are forbidden")
        source = Path(__file__).resolve().parents[1] / "var/evaluation/speed-gta-rp/source.mp4"
        if not source.is_file():
            self.skipTest("Existing permitted speech fixture is missing; downloads are forbidden")
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.run_crash_case(source, Path(root), "whisper", snapshots[0])

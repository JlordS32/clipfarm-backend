import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from textwrap import dedent
from types import TracebackType
from typing import Any, Self
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.app.process_tree import ProcessTree
from clip_factory.app.stage_bootstrap import PID_FILENAME, READY_FILENAME
from clip_factory.app.worker import stage_python
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.infrastructure.database import Database

TEST_DSN_ENV = "CLIPFARM_TEST_DATABASE_URL"
READINESS_SECONDS = 15
PROCESS_EXIT_SECONDS = 10
RECLAIM_SECONDS = 8
POLL_SECONDS = 0.05
LEASE_SECONDS = 2
STORE_LIMIT_BYTES = 1_000_000
BOOTSTRAP_WAIT_POLLS = 3
SYNCHRONIZE_AND_TERMINATE = 0x00100001
WAIT_SIGNALED = 0
WAIT_TIMEOUT = 258
WINDOWS_MILLISECONDS_PER_SECOND = 1000

SUPERVISOR_FIXTURE = dedent(
    """
    import json
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    role, directory = sys.argv[1], Path(sys.argv[2])
    fixture = str(Path(__file__).resolve())

    def publish(name, value):
        temporary = directory / (name + '.tmp')
        temporary.write_text(json.dumps(value, default=str), encoding='utf-8')
        temporary.replace(directory / name)

    def wait_forever():
        while True:
            time.sleep(0.1)

    def start_child():
        child = subprocess.Popen([sys.executable, fixture, 'child', str(directory)])
        deadline = time.monotonic() + 12
        while not (directory / 'grandchild.json').exists():
            if child.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError('Controlled descendant did not become ready')
            time.sleep(0.02)
        grandchild = json.loads((directory / 'grandchild.json').read_text())
        publish('ready.json', {'child': child.pid, 'grandchild': grandchild['pid']})
        return child

    if role == 'grandchild':
        publish('grandchild.json', {'pid': os.getpid()})
        wait_forever()
    elif role == 'child':
        publish('child.json', {'pid': os.getpid()})
        subprocess.Popen([sys.executable, fixture, 'grandchild', str(directory)])
        wait_forever()
    elif role == 'bootstrap':
        import types
        from clip_factory.app import stage_bootstrap

        def execute_controlled_stage():
            publish('executed.json', {'pid': os.getpid()})
            start_child()
            wait_forever()

        injected = types.ModuleType('clip_factory.app.stage_entry')
        injected.main = execute_controlled_stage
        sys.modules[injected.__name__] = injected
        original_sleep = stage_bootstrap.time.sleep
        polls = 0

        def observed_wait(seconds):
            global polls
            polls += 1
            if polls == 3:
                publish('bootstrap-waiting.json', {
                    'polls': polls, 'pid': os.getpid(), 'prefix': sys.prefix,
                })
            original_sleep(seconds)

        stage_bootstrap.time.sleep = observed_wait
        sys.argv = [fixture, str(directory / 'claim.json')]
        stage_bootstrap.main()
    else:
        from clip_factory.app.process_tree import ensure_worker_containment
        ensure_worker_containment()
        if role == 'supervisor':
            start_child()
            wait_forever()
        elif role == 'queue-supervisor':
            from clip_factory.app.settings import ServiceSettings
            from clip_factory.app.worker import worker_once
            from clip_factory.features.jobs import JobQueue, QueuePolicy
            from clip_factory.infrastructure.database import Database

            class ControlledStage:
                def __init__(self, claim, settings):
                    publish('claim.json', claim)
                    self.process = start_child()

                def poll(self):
                    return self.process.poll()

                def stop(self):
                    if self.process.poll() is None:
                        self.process.kill()
                    self.process.wait(timeout=10)

                def close(self):
                    self.stop()

                def outcome(self):
                    raise AssertionError('Controlled stage never completes normally')

            database = Database(os.environ['CLIPFARM_TEST_DATABASE_URL'])
            queue = JobQueue(database, QueuePolicy(lease_seconds=2))
            settings = ServiceSettings(
                database_url=os.environ['CLIPFARM_TEST_DATABASE_URL'],
                artifact_root=directory / 'artifacts',
                work_root=directory / 'work',
                heartbeat_seconds=0.1,
            )
            worker_once(queue, settings, 'crash-supervisor', factory=ControlledStage)
    """
)


class NativeSupervisor:
    def __init__(self, directory: Path, role: str, database_url: str | None = None) -> None:
        self.directory = directory
        self.role = role
        self.environment = dict(os.environ)
        if database_url is not None:
            self.environment[TEST_DSN_ENV] = database_url
        self.handles: dict[str, int] = {}
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        self.kernel.OpenProcess.restype = ctypes.c_void_p
        self.kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.kernel.WaitForSingleObject.restype = ctypes.c_uint32
        self.kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self.kernel.CloseHandle.argtypes = [ctypes.c_void_p]

    def __enter__(self) -> Self:
        fixture = self.directory / "supervisor_fixture.py"
        fixture.write_text(SUPERVISOR_FIXTURE, encoding="utf-8")
        self.log = (self.directory / "supervisor.log").open("w", encoding="utf-8")
        executable = stage_python(self.environment) if self.role == "bootstrap" else sys.executable
        self.process = subprocess.Popen(
            [executable, str(fixture), self.role, str(self.directory)],
            env=self.environment,
            stdout=self.log,
            stderr=self.log,
        )
        return self

    def wait_ready(self) -> None:
        deadline = time.monotonic() + READINESS_SECONDS
        ready = self.directory / "ready.json"
        while not ready.exists():
            if self.process.poll() is not None:
                raise AssertionError("Native supervisor exited before descendants became ready")
            if time.monotonic() >= deadline:
                raise AssertionError("Native supervisor descendants did not become ready")
            time.sleep(POLL_SECONDS)
        descendants = json.loads(ready.read_text(encoding="utf-8"))
        for name, pid in descendants.items():
            handle = self.kernel.OpenProcess(SYNCHRONIZE_AND_TERMINATE, False, pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            self.handles[name] = handle
            if self.kernel.WaitForSingleObject(handle, 0) != WAIT_TIMEOUT:
                raise AssertionError("Controlled descendant exited before supervisor hard kill")

    def kill(self) -> None:
        self.process.kill()
        self.process.wait(timeout=PROCESS_EXIT_SECONDS)

    def wait_descendants(self) -> dict[str, int]:
        return {
            name: self.kernel.WaitForSingleObject(
                handle, PROCESS_EXIT_SECONDS * WINDOWS_MILLISECONDS_PER_SECOND
            )
            for name, handle in self.handles.items()
        }

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if self.process.poll() is None:
                self.kill()
            for name in ("child", "grandchild", "bootstrap-waiting"):
                if name not in self.handles and (self.directory / (name + ".json")).exists():
                    pid = json.loads((self.directory / (name + ".json")).read_text())["pid"]
                    handle = self.kernel.OpenProcess(SYNCHRONIZE_AND_TERMINATE, False, pid)
                    if handle:
                        self.handles[name] = handle
            for handle in self.handles.values():
                if self.kernel.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT:
                    self.kernel.TerminateProcess(handle, 1)
                    self.kernel.WaitForSingleObject(
                        handle, PROCESS_EXIT_SECONDS * WINDOWS_MILLISECONDS_PER_SECOND
                    )
                self.kernel.CloseHandle(handle)
        finally:
            self.log.close()


@unittest.skipUnless(sys.platform == "win32", "Native Windows supervisor recovery")
class WorkerContainmentRecoveryTests(unittest.TestCase):
    def test_bootstrap_admits_descendants_only_after_per_stage_containment(self) -> None:
        # Controlled stage injection exercises the actual bootstrap admission barrier.
        parent_pid = os.getpid()
        with (
            tempfile.TemporaryDirectory() as root,
            NativeSupervisor(Path(root), "bootstrap") as stage,
        ):
            waiting = Path(root) / "bootstrap-waiting.json"
            deadline = time.monotonic() + READINESS_SECONDS
            while not waiting.exists():
                self.assertIsNone(stage.process.poll(), "Bootstrap exited before admission")
                self.assertLess(time.monotonic(), deadline, "Bootstrap did not reach its wait loop")
                time.sleep(POLL_SECONDS)
            self.assertEqual(json.loads(waiting.read_text())["polls"], BOOTSTRAP_WAIT_POLLS)
            self.assertFalse((Path(root) / "executed.json").exists())
            self.assertFalse((Path(root) / "child.json").exists())
            self.assertFalse((Path(root) / "grandchild.json").exists())

            tree = ProcessTree(stage.process.pid)
            try:
                interpreter_pid = int((Path(root) / PID_FILENAME).read_text(encoding="utf-8"))
                self.assertEqual(json.loads(waiting.read_text())["pid"], interpreter_pid)
                self.assertEqual(interpreter_pid, stage.process.pid)
                self.assertEqual(
                    Path(json.loads(waiting.read_text())["prefix"]).resolve(),
                    Path(sys.prefix).resolve(),
                )
                interpreter_handle = stage.kernel.OpenProcess(
                    SYNCHRONIZE_AND_TERMINATE, False, interpreter_pid
                )
                self.assertTrue(interpreter_handle)
                stage.handles["interpreter"] = interpreter_handle
                (Path(root) / READY_FILENAME).touch()
                stage.wait_ready()
                self.assertTrue((Path(root) / "executed.json").is_file())
                tree.close()
                stage.process.wait(timeout=PROCESS_EXIT_SECONDS)
                self.assertEqual(
                    stage.wait_descendants(),
                    {
                        "interpreter": WAIT_SIGNALED,
                        "child": WAIT_SIGNALED,
                        "grandchild": WAIT_SIGNALED,
                    },
                )
                self.assertEqual(os.getpid(), parent_pid)
            finally:
                tree.close()

    def test_hard_killed_supervisor_terminates_child_and_grandchild(self) -> None:
        with (
            tempfile.TemporaryDirectory() as root,
            NativeSupervisor(Path(root), "supervisor") as supervisor,
        ):
            supervisor.wait_ready()
            supervisor.kill()
            self.assertEqual(
                supervisor.wait_descendants(),
                {"child": WAIT_SIGNALED, "grandchild": WAIT_SIGNALED},
            )


@unittest.skipUnless(
    sys.platform == "win32" and os.getenv(TEST_DSN_ENV),
    "Requires native Windows and disposable PostgreSQL",
)
class WorkerQueueCrashRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.base_dsn = os.environ[TEST_DSN_ENV]
        cls.schema = "worker_recovery_" + uuid4().hex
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

    def test_hard_killed_worker_reclaims_controlled_stage_without_losing_source(self) -> None:
        # This injects a supervisor crash around a sleeping stage, not a codec/model run.
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "source.fixture"
            source_bytes = b"immutable permitted recovery fixture"
            source.write_bytes(source_bytes)
            store = FilesystemArtifactStore(directory / "store", STORE_LIMIT_BYTES)
            artifact_id = store.put_file(source)
            queue = JobQueue(self.db, QueuePolicy(lease_seconds=LEASE_SECONDS))
            metadata = {
                "media_artifact_id": artifact_id,
                "credit": {"creator": "recovery fixture"},
                "artifacts": [
                    {"id": artifact_id, "size_bytes": len(source_bytes), "kind": "source"}
                ],
            }
            snapshot = {"version": "controlled-stage-v1"}
            run = queue.submit("recovery-source", metadata, snapshot, "fixture", str(uuid4()))
            with NativeSupervisor(directory, "queue-supervisor", self.dsn) as supervisor:
                supervisor.wait_ready()
                old_claim = json.loads((directory / "claim.json").read_text(encoding="utf-8"))
                current = queue.get_run(run["id"])
                assert current is not None
                self.assertEqual(current["state"], "running")
                self.assertEqual(current["jobs"][0]["attempts"], 1)
                supervisor.kill()
                self.assertEqual(
                    supervisor.wait_descendants(),
                    {"child": WAIT_SIGNALED, "grandchild": WAIT_SIGNALED},
                )

            deadline = time.monotonic() + RECLAIM_SECONDS
            recovered: dict[str, Any] | None = None
            while recovered is None and time.monotonic() < deadline:
                recovered = queue.claim("replacement-worker")
                if recovered is None:
                    time.sleep(POLL_SECONDS)
            assert recovered is not None
            self.assertEqual(recovered["id"], old_claim["id"])
            self.assertEqual(recovered["attempts"], 2)
            self.assertNotEqual(recovered["lease_token"], old_claim["lease_token"])
            self.assertEqual(recovered["source_metadata"], metadata)
            self.assertEqual(recovered["snapshot"], snapshot)
            self.assertEqual(store.path_for(artifact_id).read_bytes(), source_bytes)
            self.assertFalse(
                queue.complete(old_claim["id"], old_claim["lease_token"], {}, [], None)
            )
            self.assertTrue(
                queue.complete(
                    recovered["id"], recovered["lease_token"], {"recovered_fixture": True}, [], None
                )
            )
            completed = queue.get_run(run["id"])
            assert completed is not None
            self.assertEqual(completed["state"], "succeeded")
            self.assertEqual(completed["context"], {"recovered_fixture": True})
            self.assertEqual(completed["invocations"], [])

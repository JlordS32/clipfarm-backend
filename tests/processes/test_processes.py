import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.commands.service import background_processes
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.processes import ChildSpec, Heartbeat, HeartbeatStore, Supervisor
from clip_factory.features.processes.supervisor import RESTART_INITIAL_SECONDS, STABLE_SECONDS

TEST_TOKEN = "processes-owner-token-" + "x" * 32
SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]
CRASHER = [sys.executable, "-c", "raise SystemExit(3)"]
INTERRUPTED = [sys.executable, "-c", "raise SystemExit(130)"]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class SupervisorTests(unittest.TestCase):
    def test_crashed_child_restarts_after_backoff_and_resets_when_stable(self) -> None:
        clock = FakeClock()
        launched: list[subprocess.Popen[bytes]] = []

        def launch(
            command: list[str], environment: dict[str, str] | None
        ) -> subprocess.Popen[bytes]:
            process = subprocess.Popen(command, env=environment)
            launched.append(process)
            return process

        supervisor = Supervisor(
            [ChildSpec("crasher", CRASHER)], launch=launch, clock=clock, report=lambda _: None
        )
        child = supervisor.children[0]
        supervisor._spawn(child)
        launched[-1].wait(timeout=30)

        supervisor.poll()
        self.assertIsNone(child.process)
        self.assertEqual(len(launched), 1)

        clock.now += RESTART_INITIAL_SECONDS
        supervisor.poll()
        self.assertEqual((len(launched), child.restarts), (2, 1))
        launched[-1].wait(timeout=30)

        # Repeated crashes back off further; a long healthy run resets the delay.
        supervisor.poll()
        self.assertEqual(child.backoff, RESTART_INITIAL_SECONDS * 4)
        child.spec = ChildSpec("sleeper", SLEEPER)
        clock.now += RESTART_INITIAL_SECONDS * 2
        supervisor.poll()
        clock.now += STABLE_SECONDS
        supervisor.poll()
        self.assertEqual(child.backoff, RESTART_INITIAL_SECONDS)
        supervisor.stop()
        self.assertIsNotNone(launched[-1].poll())

    def test_child_stopped_by_ctrl_c_is_not_restarted(self) -> None:
        clock = FakeClock()
        reports: list[str] = []
        supervisor = Supervisor(
            [ChildSpec("worker", INTERRUPTED)], clock=clock, report=reports.append
        )
        child = supervisor.children[0]
        supervisor._spawn(child)
        assert child.process is not None
        child.process.wait(timeout=30)

        supervisor.poll()
        clock.now += RESTART_INITIAL_SECONDS * 10
        supervisor.poll()
        self.assertIsNone(child.process)
        self.assertEqual(child.restarts, 0)
        self.assertEqual(reports[-1], "worker stopped by Ctrl+C")

    def test_stop_terminates_running_children(self) -> None:
        supervisor = Supervisor(
            [ChildSpec("a", SLEEPER), ChildSpec("b", SLEEPER)], report=lambda _: None
        )
        supervisor.start()
        processes = [child.process for child in supervisor.children]
        supervisor.stop()
        self.assertTrue(
            all(process is not None and process.poll() is not None for process in processes)
        )

    def test_factory_launches_one_scanner_and_requested_workers(self) -> None:
        specs = background_processes(2)
        self.assertEqual(
            [spec.name for spec in specs],
            ["scanner", "publisher", "live", "recorder", "worker-1", "worker-2"],
        )
        self.assertEqual(
            [spec.command[-3:] for spec in specs],
            [
                ["-m", "clip_factory.app.commands.service", role]
                for role in ("scanner", "publisher", "live", "recorder", "worker", "worker")
            ],
        )


@requires_postgres
class HeartbeatTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("processes_test")
        self.store = HeartbeatStore(self.isolated.db)

    def tearDown(self) -> None:
        self.isolated.close()

    def test_running_processes_are_online_and_removed_when_they_stop(self) -> None:
        self.assertEqual(self.store.status()["scanners_online"], 0)
        with (
            Heartbeat(self.store, str(uuid4()), "scanner"),
            Heartbeat(self.store, str(uuid4()), "worker"),
        ):
            status = self.store.status()
            self.assertEqual((status["scanners_online"], status["workers_online"]), (1, 1))
        self.assertEqual(self.store.status()["processes"], [])

    def test_silent_process_goes_offline(self) -> None:
        self.store.beat("stale", "worker")
        with self.isolated.db.connection() as connection:
            connection.execute(
                "UPDATE process_heartbeats SET last_seen_at=now()-interval '5 minutes'"
            )
        status = self.store.status()
        self.assertEqual(status["workers_online"], 0)
        self.assertFalse(status["processes"][0]["online"])

    def test_api_reports_process_status(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            settings = ServiceSettings(
                database_url=self.isolated.dsn,
                api_token=TEST_TOKEN,
                artifact_root=Path(root) / "artifacts",
                work_root=Path(root) / "work",
            )
            with TestClient(create_app(settings, self.isolated.db)) as client:
                self.store.beat("api-check", "scanner")
                response = client.get(
                    "/v1/processes", headers={"Authorization": f"Bearer {TEST_TOKEN}"}
                )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            (response.json()["scanners_online"], response.json()["workers_online"]), (1, 0)
        )


if __name__ == "__main__":
    unittest.main()

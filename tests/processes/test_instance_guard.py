import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

from clip_factory.features.processes import (
    ChildSpec,
    InstanceLock,
    InstanceRunning,
    Supervisor,
    ensure_port_free,
)


class InstanceGuardTests(unittest.TestCase):
    def test_second_start_for_one_data_folder_is_refused_until_the_first_ends(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "clipfarm-start.lock"
            first = InstanceLock(path)
            first.acquire()
            with self.assertRaises(InstanceRunning):
                InstanceLock(path).acquire()
            first.release()
            again = InstanceLock(path)
            again.acquire()
            again.release()

    def test_port_already_listening_is_reported_before_children_start(self) -> None:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            port = listener.getsockname()[1]
            with self.assertRaises(InstanceRunning):
                ensure_port_free("127.0.0.1", port)
        ensure_port_free("127.0.0.1", port)


@unittest.skipUnless(sys.platform == "win32", "Job Object containment is Windows-only")
class ChildContainmentTests(unittest.TestCase):
    def test_children_end_when_the_supervising_process_releases_them(self) -> None:
        from clip_factory.app.worker.process_tree import ProcessTree

        trees: list[ProcessTree] = []

        def contain(pid: int) -> None:
            if trees:
                trees[0].add_process(pid)
            else:
                trees.append(ProcessTree(pid))

        spec = ChildSpec("sleeper", [sys.executable, "-c", "import time; time.sleep(60)"])
        supervisor = Supervisor([spec], contain=contain, report=lambda _: None)
        supervisor.start()
        process = supervisor.children[0].process
        assert process is not None
        try:
            # Closing the Job Object is what Windows does when `clipfarm start` dies without Ctrl+C.
            trees[0].close()
            deadline = time.monotonic() + 10
            while process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertIsNotNone(process.poll())
        finally:
            supervisor._stopping.set()
            if process.poll() is None:
                process.kill()


if __name__ == "__main__":
    unittest.main()

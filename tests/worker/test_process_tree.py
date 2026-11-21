import ctypes
import subprocess
import sys
import unittest

from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.process_tree import ProcessTree


class SettingsTests(unittest.TestCase):
    def test_private_service_rejects_external_binding_and_invalid_limits(self) -> None:
        for values in [{"host": "0.0.0.0"}, {"port": 0}, {"heartbeat_seconds": 0}]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                ServiceSettings(database_url="unused", **values)


@unittest.skipUnless(sys.platform == "win32", "Windows Job Object integration")
class ProcessTreeTests(unittest.TestCase):
    def test_closing_job_kills_stage_and_its_descendant(self) -> None:
        script = (
            "import subprocess,sys,time; sys.stdin.readline(); "
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
            "print(child.pid,flush=True); time.sleep(60)"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        tree = ProcessTree(process.pid)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = None
        try:
            assert process.stdin is not None and process.stdout is not None
            process.stdin.write("start\n")
            process.stdin.flush()
            pid = int(process.stdout.readline())
            synchronize_access = 0x00100000
            handle = kernel.OpenProcess(synchronize_access, False, pid)
            self.assertTrue(handle)
            tree.close()
            process.wait(timeout=10)
            wait_timeout_ms = 10000
            self.assertEqual(kernel.WaitForSingleObject(handle, wait_timeout_ms), 0)
        finally:
            tree.close()
            process.wait(timeout=10)
            if handle:
                kernel.CloseHandle(handle)
            if process.stdin:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()

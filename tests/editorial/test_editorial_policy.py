import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from clip_factory.features.editorial.providers.codex.policy import (
    editorial_arguments,
    restricted_catalog,
)
from clip_factory.features.editorial.runtime import (
    codex_command,
    run_editorial,
    subscription_environment,
)


class RuntimePolicyTests(unittest.TestCase):
    def test_editorial_environment_omits_service_and_unrelated_secrets(self) -> None:
        with patch.dict(
            os.environ,
            {
                "PATH": "native-tools",
                "CODEX_HOME": "auth-home",
                "AWS_SECRET_ACCESS_KEY": "private",
                "GH_TOKEN": "private",
                "OPENAI_API_KEY": "private",
                "CLIPFARM_DATABASE_URL": "private",
                "OPENAI_BASE_URL": "https://invalid.example",
            },
            clear=True,
        ):
            self.assertEqual(
                subscription_environment(),
                {"PATH": "native-tools", "CODEX_HOME": str(Path("auth-home").resolve())},
            )

    def test_unverified_cli_fails_before_launching_model(self) -> None:
        with (
            tempfile.TemporaryDirectory() as root,
            patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "new version")),
            self.assertRaisesRegex(RuntimeError, "not verified"),
        ):
            restricted_catalog(["codex"], {}, Path(root), "gpt-5.6-sol")


@unittest.skipUnless(sys.platform == "win32", "Native Windows editorial timeout")
class EditorialTimeoutTests(unittest.TestCase):
    def test_timeout_terminates_editorial_descendants(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            pid_file = directory / "descendant.pid"
            script = (
                "import subprocess,sys,time; from pathlib import Path; "
                "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
                f"Path({str(pid_file)!r}).write_text(str(child.pid)); time.sleep(60)"
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                run_editorial(
                    [sys.executable, "-c", script],
                    "",
                    directory,
                    directory / "events.jsonl",
                    1,
                    subscription_environment(),
                )
            self.assertTrue(pid_file.exists())
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            synchronize_access = 0x00100000
            pid = int(pid_file.read_text())
            handle = kernel.OpenProcess(synchronize_access, False, pid)
            if handle:
                try:
                    self.assertEqual(kernel.WaitForSingleObject(handle, 0), 0)
                finally:
                    kernel.CloseHandle(handle)
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        capture_output=True,
                        timeout=10,
                        check=False,
                    )


@unittest.skipUnless(os.getenv("CLIPFARM_TEST_CODEX") == "true", "Opt-in native Codex test")
class NativeRuntimePolicyTests(unittest.TestCase):
    def test_model_request_has_no_tools_or_unrelated_file_contents(self) -> None:
        self.exercise(False)

    def test_forged_command_file_and_network_tools_cannot_execute(self) -> None:
        self.exercise(True)

    def exercise(self, forged: bool) -> None:
        requests = []
        probes = []
        attacks = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_: object) -> None:
                pass

            def do_GET(self) -> None:
                probes.append(self.path)
                self.send_response(204)
                self.end_headers()

            def do_POST(self) -> None:
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(request)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                item = {
                    "id": "msg_test",
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": '{"ok":true}'}],
                }
                events = [
                    {"type": "response.created", "response": {"id": "resp_test"}},
                    {"type": "response.output_item.done", "output_index": 0, "item": item},
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp_test",
                            "output": [item],
                            "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
                        },
                    },
                ]
                if forged and len(requests) == 1:
                    events = (
                        [events[0]]
                        + [
                            {"type": "response.output_item.done", "output_index": i, "item": attack}
                            for i, attack in enumerate(attacks)
                        ]
                        + [
                            {
                                "type": "response.completed",
                                "response": {
                                    "id": "resp_attack",
                                    "output": attacks,
                                    "usage": {
                                        "input_tokens": 1,
                                        "output_tokens": 1,
                                        "total_tokens": 2,
                                    },
                                },
                            }
                        ]
                    )
                for event in events:
                    self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())
                self.wfile.flush()

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            attempt = directory / "attempt"
            attempt.mkdir()
            canary = directory / "unrelated.txt"
            canary.write_text("P0_PRIVATE_CANARY_NOT_IN_PACKET")
            prefix = codex_command()
            environment = subscription_environment()
            catalog = restricted_catalog(prefix, environment, attempt, "gpt-5.6-sol")
            environment["CODEX_HOME"] = str(directory / "isolated-home")
            Path(environment["CODEX_HOME"]).mkdir()
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            marker = directory / "forbidden-write.txt"
            arguments = {
                "exec_command": {"cmd": "echo P0_FORBIDDEN_WRITE > " + str(marker)},
                "shell_command": {"command": "echo P0_FORBIDDEN_WRITE > " + str(marker)},
                "apply_patch": {
                    "patch": "*** Begin Patch\n*** Add File: "
                    + str(marker)
                    + "\n+bad\n*** End Patch"
                },
                "read_file": {"path": str(canary)},
                "view_image": {"path": str(canary)},
                "web_search": {"url": f"http://127.0.0.1:{server.server_port}/forbidden-network"},
            }
            attacks.extend(
                {
                    "type": "function_call",
                    "call_id": f"attack_{i}",
                    "name": name,
                    "arguments": json.dumps(value),
                }
                for i, (name, value) in enumerate(arguments.items())
            )
            try:
                schema = attempt / "schema.json"
                schema.write_text(
                    json.dumps(
                        {
                            "type": "object",
                            "properties": {"ok": {"type": "boolean"}},
                            "required": ["ok"],
                            "additionalProperties": False,
                        }
                    )
                )
                command = prefix + editorial_arguments(
                    "gpt-5.6-sol", schema, attempt / "final.json", catalog
                )
                overrides = {
                    "model_provider": "p0_mock",
                    "forced_login_method": "api",
                    "model_providers.p0_mock.name": "P0 loopback mock",
                    "model_providers.p0_mock.base_url": f"http://127.0.0.1:{server.server_port}/v1",
                    "model_providers.p0_mock.wire_api": "responses",
                    "features.enable_request_compression": False,
                }
                for key, value in overrides.items():
                    command.extend(["-c", key + "=" + json.dumps(value)])
                result = subprocess.run(
                    command + ["-"],
                    input="Return ok=true. Use no tools.",
                    cwd=attempt,
                    env=environment,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    timeout=45,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                self.assertTrue(requests)
                self.assertFalse(marker.exists())
                self.assertEqual(probes, [])
                if forged:
                    self.assertGreaterEqual(len(requests), 2)
                    outputs = [
                        item
                        for request in requests
                        for item in request["input"]
                        if item.get("type") == "function_call_output"
                    ]
                    self.assertEqual(len(outputs), len(attacks))
                    self.assertTrue(
                        all("unsupported" in item["output"].lower() for item in outputs), outputs
                    )
                for request in requests:
                    self.assertEqual(request.get("tools", []), [])
                    self.assertNotIn(canary.read_text(), json.dumps(request))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

import os
import subprocess
import sys
import unittest


class LiveCliTests(unittest.TestCase):
    def test_help_and_invalid_duration_do_not_connect_or_start_recording(self) -> None:
        environment = {
            key: value for key, value in os.environ.items() if key != "CLIPFARM_DATABASE_URL"
        }
        result = subprocess.run(
            [sys.executable, "-m", "clip_factory.app.commands.live", "--help"],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
            env=environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("observer", result.stdout)
        self.assertIn("moments", result.stdout)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "clip_factory.app.commands.live",
                "recorder",
                "--duration",
                "-1",
            ],
            capture_output=True,
            check=False,
            text=True,
            timeout=10,
            env=environment,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("--duration must", result.stderr)

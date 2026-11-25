import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from clip_factory.app.local_env import load_local_environment
from clip_factory.features.editorial import accounts
from clip_factory.features.editorial.accounts import EDITORIAL_ACCOUNTS, ProviderAccount
from clip_factory.features.editorial.providers.codex import usage


def completed(
    stdout: str = "", stderr: str = "", code: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout, stderr)


class SignInStatusTests(unittest.TestCase):
    def test_claude_counts_only_a_subscription_sign_in(self) -> None:
        def status(**fields: object) -> str:
            return json.dumps(
                {"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro", **fields}
            )

        cases = [
            (completed(status()), (True, "pro")),
            (completed(status(subscriptionType="unknown")), (True, None)),
            (completed(status(authMethod="api_key")), (False, None)),
            (completed(status(loggedIn=False)), (False, None)),
            (completed(status(), code=1), (None, None)),
            (completed("not json"), (None, None)),
            (completed(json.dumps({"loggedIn": "yes"})), (None, None)),
        ]
        for result, expected in cases:
            self.assertEqual(accounts._claude_status(result), expected, result.stdout)

    def test_codex_counts_only_a_chatgpt_sign_in(self) -> None:
        self.assertEqual(
            accounts._codex_status(completed("Logged in using ChatGPT")), (True, "chatgpt")
        )
        self.assertEqual(
            accounts._codex_status(completed("Logged in using an API key")), (False, None)
        )
        self.assertEqual(
            accounts._codex_status(completed(stderr="Not logged in", code=1)), (False, None)
        )
        self.assertEqual(accounts._codex_status(completed("something else")), (None, None))

    def test_logins_never_choose_paid_api_billing(self) -> None:
        claude = EDITORIAL_ACCOUNTS["claude"].login_arguments
        self.assertIn("--claudeai", claude)
        self.assertNotIn("--console", claude)
        self.assertIn('forced_login_method="chatgpt"', EDITORIAL_ACCOUNTS["codex"].login_arguments)

    def test_login_prepares_the_dedicated_folder_and_logout_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            dedicated = Path(folder) / "claude"
            credentials = SimpleNamespace(
                environment=lambda mode: {"HOME": folder},
                dedicated_directory=lambda mode: dedicated,
            )
            account = ProviderAccount(
                "claude",
                credentials,
                lambda mode: ["claude"],
                "1",
                (),
                ("auth", "login"),
                ("auth", "logout"),  # type: ignore[arg-type]
                accounts._claude_status,
            )
            with patch.object(accounts.subprocess, "run", return_value=completed()) as run:
                account.run_auth("logout", "dedicated")
                self.assertFalse(dedicated.exists())
                account.run_auth("login", "dedicated")
            self.assertTrue(dedicated.is_dir())
            self.assertEqual(run.call_args_list[-1].args[0], ["claude", "auth", "login"])
            self.assertEqual(run.call_args_list[-1].kwargs["cwd"], dedicated)

    def test_a_missing_cli_is_reported_not_raised(self) -> None:
        account = ProviderAccount(
            "claude",
            SimpleNamespace(environment=lambda mode: {}, mode="shared"),  # type: ignore[arg-type]
            lambda mode: (_ for _ in ()).throw(FileNotFoundError()),
            "1",
            (),
            (),
            (),
            accounts._claude_status,
        )
        status = account.status()
        self.assertEqual((status.signed_in, status.error_code), (None, "cli_unavailable"))


class CodexUsageTests(unittest.TestCase):
    def usage(self, payload: object) -> object:
        with patch.object(usage, "_rate_limits", return_value=payload):
            return usage.read_usage("shared")

    def test_limits_are_read_and_invalid_windows_skipped(self) -> None:
        reset = int(datetime(2026, 11, 25, tzinfo=UTC).timestamp())
        windows = self.usage(
            {
                "rateLimits": {
                    "primary": {"usedPercent": 42.5, "windowDurationMins": 300, "resetsAt": reset},
                    "secondary": {"usedPercent": 140, "windowDurationMins": 10_080},
                }
            }
        )
        self.assertEqual(len(windows), 1)  # type: ignore[arg-type]
        self.assertEqual(windows[0]["used_percent"], 42.5)  # type: ignore[index]
        self.assertEqual(windows[0]["resets_at"], datetime(2026, 11, 25, tzinfo=UTC))  # type: ignore[index]

    def test_no_limits_or_a_failed_read_is_none(self) -> None:
        self.assertIsNone(self.usage({}))
        with patch.object(usage, "_rate_limits", side_effect=ValueError("no usage")):
            self.assertIsNone(usage.read_usage("shared"))


class LocalEnvironmentTests(unittest.TestCase):
    def test_env_file_fills_only_unset_clipfarm_settings(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, ".env").write_text(
                '﻿# comment\nCLIPFARM_API_PORT = 8100\nCLIPFARM_DEFAULT_MODEL="gpt-5"\n'
                "CLIPFARM_EDITORIAL_ENABLED=true\nPATH=/tmp/evil\nnot a setting\n",
                encoding="utf-8",
            )
            environment = {"CLIPFARM_EDITORIAL_ENABLED": "false", "PATH": "original"}
            with patch.dict(os.environ, environment, clear=True):
                load_local_environment(Path(folder))
                self.assertEqual(os.environ["CLIPFARM_API_PORT"], "8100")
                self.assertEqual(os.environ["CLIPFARM_DEFAULT_MODEL"], "gpt-5")
                self.assertEqual(os.environ["CLIPFARM_EDITORIAL_ENABLED"], "false")
                self.assertEqual(os.environ["PATH"], "original")
                load_local_environment(Path(folder) / "missing")


if __name__ == "__main__":
    unittest.main()

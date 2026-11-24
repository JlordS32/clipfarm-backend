import os
import subprocess
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from clip_factory.features.editorial import EDITORIAL_ACCOUNTS
from clip_factory.features.editorial.runtime import codex_command, subscription_environment

ACCOUNTS_MODULE = "clip_factory.features.editorial.accounts"


class EditorialAccountTests(unittest.TestCase):
    def test_codex_worker_and_login_share_dedicated_storage(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            personal = Path(root) / "personal"
            dedicated = Path(root) / "service"
            home = {"HOME": root, "USERPROFILE": root}
            with (
                patch.dict(
                    os.environ,
                    {
                        **home,
                        "CODEX_HOME": str(personal),
                        "CLIPFARM_CODEX_HOME": str(dedicated),
                        "OPENAI_API_KEY": "discard-me",
                    },
                    clear=True,
                ),
                patch("shutil.which", return_value="codex.exe"),
                patch(
                    f"{ACCOUNTS_MODULE}.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0),
                ) as run,
            ):
                self.assertEqual(EDITORIAL_ACCOUNTS["codex"].run_auth("login"), 0)
                self.assertEqual(run.call_args.kwargs["env"], subscription_environment())
                self.assertEqual(
                    subscription_environment(), {**home, "CODEX_HOME": str(dedicated.resolve())}
                )
                self.assertEqual(run.call_args.args[0][:3], codex_command())
                self.assertIn('cli_auth_credentials_store="file"', codex_command())
                self.assertEqual(os.environ["CODEX_HOME"], str(personal))
                self.assertFalse(personal.exists())

    def test_dedicated_configuration_cannot_point_to_terminal_folder(self) -> None:
        with (
            tempfile.TemporaryDirectory() as root,
            patch.dict(
                os.environ,
                {
                    "HOME": root,
                    "USERPROFILE": root,
                    "CODEX_HOME": root,
                    "CLIPFARM_CODEX_HOME": root,
                },
                clear=True,
            ),
            self.assertRaises(ValueError),
        ):
            subscription_environment()

    def test_claude_checks_subscription_with_dedicated_config_and_sanitizes_status(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            config = str(Path(root).resolve())
            home = {"HOME": root, "USERPROFILE": root}
            with (
                patch.dict(
                    os.environ,
                    {
                        **home,
                        "CLAUDE_CONFIG_DIR": str(Path(root) / "personal"),
                        "CLIPFARM_CLAUDE_CONFIG_DIR": config,
                        "CLAUDE_CODE_OAUTH_TOKEN": "discard-me",
                        "ANTHROPIC_API_KEY": "discard-me",
                    },
                    clear=True,
                ),
                patch("shutil.which", return_value="claude.exe"),
                patch(
                    f"{ACCOUNTS_MODULE}._probe",
                    side_effect=[
                        subprocess.CompletedProcess([], 0, "2.1.331 (Claude Code)", ""),
                        subprocess.CompletedProcess(
                            [],
                            0,
                            '{"loggedIn":true,"authMethod":"claude.ai","subscriptionType":"pro",'
                            '"email":"fixture@example.com"}',
                            "",
                        ),
                    ],
                ) as probe,
            ):
                status = EDITORIAL_ACCOUNTS["claude"].status()
                self.assertEqual(status.credential_mode, "dedicated")
                self.assertTrue(status.signed_in)
                self.assertTrue(status.version_matches)
                self.assertEqual(status.plan_type, "pro")
                self.assertNotIn("fixture@example.com", str(asdict(status)))
                self.assertNotIn(config, str(asdict(status)))
                self.assertEqual(probe.call_args.args[1], {**home, "CLAUDE_CONFIG_DIR": config})

    def test_codex_status_rejects_paid_api_login(self) -> None:
        with (
            patch.dict(os.environ, clear=True),
            patch("shutil.which", return_value="codex.exe"),
            patch(
                f"{ACCOUNTS_MODULE}._probe",
                side_effect=[
                    subprocess.CompletedProcess([], 0, "codex-cli 0.154.0", ""),
                    subprocess.CompletedProcess([], 0, "Logged in using an API key", ""),
                ],
            ),
        ):
            status = EDITORIAL_ACCOUNTS["codex"].status()
            self.assertFalse(status.signed_in)
            self.assertEqual(status.credential_mode, "shared")

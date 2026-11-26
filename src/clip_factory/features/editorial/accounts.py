import json
import logging
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from clip_factory.infrastructure.logging import log_event

from .credentials import CLAUDE_CREDENTIALS, CODEX_CREDENTIALS, CredentialMode, CredentialProfile
from .providers.codex.policy import CLI_VERSION as CODEX_CLI_VERSION
from .providers.codex.policy import CODEX_PROVIDER
from .runtime import codex_command, codex_subscription_active

logger = logging.getLogger(__name__)
CLAUDE_PROVIDER = "claude"
CLAUDE_CLI_VERSION = "2.1.331"
CLI_PROBE_TIMEOUT_SECONDS = 8
CLI_VERSION_PATTERN = re.compile(r"(?:codex-cli )?(\d+\.\d+\.\d+)(?: \(Claude Code\))?")
CLAUDE_PLANS = frozenset({"free", "pro", "max", "team", "enterprise"})
PRIVATE_DIRECTORY_MODE = 0o700
AuthAction = Literal["login", "logout"]


def compatible_version(installed: str | None, pinned: str) -> bool:
    """The pinned release or a later patch of the same minor version. CLIs update themselves often, and a
    patch keeps the output format the adapter reads; a new minor or major version waits for a review."""
    if installed is None:
        return False
    try:
        have = tuple(int(part) for part in installed.split("."))
        want = tuple(int(part) for part in pinned.split("."))
    except ValueError:
        return False
    return len(have) == len(want) == 3 and have[:2] == want[:2] and have[2] >= want[2]


def _claude_command(_mode: CredentialMode | None) -> list[str]:
    executable = shutil.which(CLAUDE_PROVIDER)
    if executable is None or Path(executable).suffix.lower() in {".cmd", ".bat", ".ps1"}:
        raise FileNotFoundError("Native Claude Code CLI unavailable")
    return [executable]


def _codex_status(result: subprocess.CompletedProcess[str]) -> tuple[bool | None, str | None]:
    if codex_subscription_active(result):
        return True, "chatgpt"
    output = (result.stdout + result.stderr).casefold()
    if "not logged in" in output or "logged in using" in output:
        return False, None
    return None, None


def _claude_status(result: subprocess.CompletedProcess[str]) -> tuple[bool | None, str | None]:
    try:
        status = json.loads(result.stdout)
    except ValueError:
        return None, None
    if not isinstance(status, dict) or type(status.get("loggedIn")) is not bool:
        return None, None
    if not status["loggedIn"] or status.get("authMethod") != "claude.ai":
        return False, None
    if result.returncode:
        return None, None
    plan = status.get("subscriptionType")
    return True, plan if isinstance(plan, str) and plan in CLAUDE_PLANS else None


@dataclass(frozen=True)
class ProviderStatus:
    provider: str
    credential_mode: CredentialMode
    cli_version: str | None
    pinned_cli_version: str
    version_matches: bool
    signed_in: bool | None
    plan_type: str | None
    checked_at: datetime
    error_code: str | None = None


@dataclass(frozen=True)
class ProviderAccount:
    provider: str
    credentials: CredentialProfile
    command: Callable[[CredentialMode | None], list[str]]
    pinned_version: str
    status_arguments: tuple[str, ...]
    login_arguments: tuple[str, ...]
    logout_arguments: tuple[str, ...]
    parse_status: Callable[[subprocess.CompletedProcess[str]], tuple[bool | None, str | None]]

    def status(self, mode: CredentialMode | None = None) -> ProviderStatus:
        checked_at = datetime.now(UTC)
        version = None
        signed_in = None
        plan = None
        error = None
        try:
            environment = self.credentials.environment(mode)
            command = self.command(mode)
            version_result = _probe(command + ["--version"], environment)
            if not version_result.returncode:
                match = CLI_VERSION_PATTERN.fullmatch(version_result.stdout.strip())
                if match:
                    version = match[1]
            if version is None:
                error = "version_unavailable"
            else:
                signed_in, plan = self.parse_status(
                    _probe(command + list(self.status_arguments), environment)
                )
                if signed_in is None:
                    error = "status_unavailable"
        except FileNotFoundError:
            error = "cli_unavailable"
        except (RuntimeError, ValueError) as caught:
            error = "invalid_credential_config"
            log_event(
                logger,
                logging.WARNING,
                "editorial.account.unavailable",
                provider=self.provider,
                reason=error,
                detail=caught,
            )
        except subprocess.TimeoutExpired as caught:
            error = "probe_timeout"
            log_event(
                logger,
                logging.WARNING,
                "editorial.account.unavailable",
                provider=self.provider,
                reason=error,
                detail=caught,
            )
        except (OSError, subprocess.SubprocessError) as caught:
            error = "status_unavailable"
            log_event(
                logger,
                logging.WARNING,
                "editorial.account.unavailable",
                provider=self.provider,
                reason=error,
                detail=caught,
            )
        return ProviderStatus(
            self.provider,
            mode or self.credentials.mode,
            version,
            self.pinned_version,
            compatible_version(version, self.pinned_version),
            signed_in,
            plan,
            checked_at,
            error,
        )

    def run_auth(self, action: AuthAction, mode: CredentialMode | None = None) -> int:
        command = self.command(mode)
        environment = self.credentials.environment(mode)
        directory = self.credentials.dedicated_directory(mode)
        if directory is not None and action == "login":
            directory.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIRECTORY_MODE)
        arguments = self.login_arguments if action == "login" else self.logout_arguments
        return subprocess.run(
            command + list(arguments), env=environment, cwd=directory or Path.home(), check=False
        ).returncode


def _probe(command: list[str], environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        env=environment,
        cwd=Path.home(),
        encoding="utf-8",
        errors="replace",
        timeout=CLI_PROBE_TIMEOUT_SECONDS,
        check=False,
    )


EDITORIAL_ACCOUNTS = {
    CODEX_PROVIDER: ProviderAccount(
        CODEX_PROVIDER,
        CODEX_CREDENTIALS,
        codex_command,
        CODEX_CLI_VERSION.removeprefix("codex-cli "),
        ("login", "status"),
        ("login", "-c", 'forced_login_method="chatgpt"'),
        ("logout",),
        _codex_status,
    ),
    CLAUDE_PROVIDER: ProviderAccount(
        CLAUDE_PROVIDER,
        CLAUDE_CREDENTIALS,
        _claude_command,
        CLAUDE_CLI_VERSION,
        ("auth", "status", "--json"),
        ("auth", "login", "--claudeai"),
        ("auth", "logout"),
        _claude_status,
    ),
}

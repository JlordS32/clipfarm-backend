import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Literal

from clip_factory.infrastructure.logging import log_event

from .credentials import CODEX_CREDENTIALS, CredentialMode

logger = logging.getLogger(__name__)
FailureState = Literal["blocked", "waiting_quota", "auth_required"]
KNOWN_FAILURE_CODES: dict[str, FailureState] = {
    "usage_limit_reached": "waiting_quota",
    "quota_exceeded": "waiting_quota",
    # Codex reports a spent ChatGPT plan only as a sentence, with no code.
    "hit your usage limit": "waiting_quota",
    "authentication_error": "auth_required",
    "unauthorized": "auth_required",
    "model_not_found": "blocked",
}
FILE_CREDENTIAL_STORE = 'cli_auth_credentials_store="file"'


class EditorialFailure(RuntimeError):
    def __init__(self, message: str, *, state: FailureState = "blocked", ambiguous: bool) -> None:
        super().__init__(message)
        self.state = state
        self.ambiguous = ambiguous


class EditorialDisabled(RuntimeError):
    """Unattended editorial calls are disabled until the runtime is validated."""


class EditorialBudgetExhausted(RuntimeError):
    """The agent has used its per-run editorial call budget."""


class EditorialTimeoutFailure(subprocess.TimeoutExpired, EditorialFailure):
    def __init__(self, command: list[str], timeout: int) -> None:
        subprocess.TimeoutExpired.__init__(self, command, timeout)
        self.state: FailureState = "blocked"
        self.ambiguous = True


def reported_failure(events_path: Path) -> FailureState | None:
    if not events_path.is_file():
        return None
    try:
        lines = events_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as error:
        log_event(logger, logging.WARNING, "editorial.events.unreadable", reason=error)
        return None
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict) or event.get("type") not in {"error", "turn.failed"}:
            continue
        text = json.dumps(event).lower()
        for code, state in KNOWN_FAILURE_CODES.items():
            if code in text:
                return state
    return None


# Codex names when a spent plan resets, as in "try again at Nov 29th, 2026 12:39 PM", in the machine's local time.
RESET_TIME = re.compile(
    r"try again at ([A-Za-z]{3,9}) (\d{1,2})(?:st|nd|rd|th)?,? (\d{4}),? (\d{1,2}:\d{2} ?[AaPp][Mm])"
)


def reported_reset(events_path: Path) -> datetime | None:
    """When the provider said its usage limit resets, if a failure event names a time."""
    try:
        text = events_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    match = RESET_TIME.search(text)
    if match is None:
        return None
    month, day, year, clock = match.groups()
    stamp = f"{month[:3].title()} {day} {year} {clock.replace(' ', '').upper()}"
    try:
        return datetime.strptime(stamp, "%b %d %Y %I:%M%p").astimezone()
    except ValueError:
        return None


def execution_usage(events_path: Path) -> dict[str, object]:
    allowed = {"agent_message", "reasoning", "todo_list", "error"}
    usage: dict[str, object] = {}
    for line in events_path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        item = event.get("item", {})
        if (
            event.get("type") in {"item.started", "item.updated", "item.completed"}
            and item.get("type") not in allowed
        ):
            raise RuntimeError("Unexpected tool activity in editorial execution")
        if event.get("type") == "turn.completed":
            usage = event.get("usage", {})
    return usage


def codex_command(mode: CredentialMode | None = None) -> list[str]:
    executable = shutil.which("codex")
    if executable is None:
        raise FileNotFoundError("Codex CLI unavailable")
    if Path(executable).suffix.lower() in {".cmd", ".bat"}:
        node = shutil.which("node")
        script = Path(executable).parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if node is None or not script.is_file():
            raise FileNotFoundError("Cannot safely resolve the npm Codex launcher")
        # Avoid cmd.exe argument interpretation when model names or paths contain shell syntax.
        command = [node, str(script)]
    else:
        command = [executable]
    if (mode or CODEX_CREDENTIALS.mode) == "dedicated":
        command.extend(["-c", FILE_CREDENTIAL_STORE])
    return command


def subscription_environment(mode: CredentialMode | None = None) -> dict[str, str]:
    return CODEX_CREDENTIALS.environment(mode)


def codex_subscription_active(result: subprocess.CompletedProcess[str]) -> bool:
    return (
        result.returncode == 0
        and "logged in using chatgpt" in (result.stdout + result.stderr).casefold()
    )


def stop_editorial_process(
    process: subprocess.Popen[str], *, process_group: bool = False, timeout_seconds: int = 15
) -> None:
    if sys.platform == "win32":
        with suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                check=False,
                capture_output=True,
                timeout=timeout_seconds,
            )
    elif process_group:
        with suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
    with suppress(OSError):
        process.kill()


def run_editorial(
    command: list[str],
    prompt: str,
    directory: Path,
    events_path: Path,
    timeout_seconds: int,
    environment: dict[str, str],
    *,
    failure_report: Callable[[Path], FailureState | None] = reported_failure,
) -> None:
    try:
        events_file = events_path.open("w", encoding="utf-8")
    except OSError as error:
        raise EditorialFailure(
            "Editorial event recording could not start", ambiguous=False
        ) from error
    with events_file as events:
        try:
            process = subprocess.Popen(
                command,
                cwd=directory,
                env=environment,
                stdin=subprocess.PIPE,
                stdout=events,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except (OSError, ValueError) as error:
            raise EditorialFailure("Editorial process could not start", ambiguous=False) from error
        try:
            process.communicate(prompt, timeout=timeout_seconds)
        except BaseException as error:
            stop_editorial_process(process)
            with suppress(OSError, UnicodeError, subprocess.SubprocessError):
                process.communicate()
            if isinstance(error, subprocess.TimeoutExpired):
                raise EditorialTimeoutFailure(command, timeout_seconds) from error
            if isinstance(error, (OSError, UnicodeError)):
                raise EditorialFailure(
                    "Editorial transport disconnected", ambiguous=True
                ) from error
            raise
    if process.returncode:
        known_state = failure_report(events_path)
        raise EditorialFailure(
            "Editorial process failed; inspect recorded execution events",
            state=known_state or "blocked",
            ambiguous=known_state is None,
        )

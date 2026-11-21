import json
import os
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import Literal

FailureState = Literal["blocked", "waiting_quota", "auth_required"]
KNOWN_FAILURE_CODES: dict[str, FailureState] = {
    "usage_limit_reached": "waiting_quota",
    "quota_exceeded": "waiting_quota",
    "authentication_error": "auth_required",
    "unauthorized": "auth_required",
    "model_not_found": "blocked",
}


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
    except (OSError, UnicodeError):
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


def codex_command() -> list[str]:
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("Codex CLI unavailable")
    if Path(executable).suffix.lower() in {".cmd", ".bat"}:
        node = shutil.which("node")
        script = Path(executable).parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if node is None or not script.is_file():
            raise RuntimeError("Cannot safely resolve the npm Codex launcher")
        # Avoid cmd.exe argument interpretation when model names or paths contain shell syntax.
        return [node, str(script)]
    return [executable]


def subscription_environment() -> dict[str, str]:
    allowed = {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMDATA",
        "OS",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "HOME",
        "CODEX_HOME",
        "LANG",
        "LC_ALL",
        "PYTHONIOENCODING",
    }
    return {key: value for key, value in os.environ.items() if key.upper() in allowed}


def run_editorial(
    command: list[str],
    prompt: str,
    directory: Path,
    events_path: Path,
    timeout_seconds: int,
    environment: dict[str, str],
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
            try:
                if os.name == "nt":
                    with suppress(OSError, subprocess.SubprocessError):
                        subprocess.run(
                            ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                            check=False,
                            capture_output=True,
                            timeout=15,
                        )
            finally:
                with suppress(OSError):
                    process.kill()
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
        known_state = reported_failure(events_path)
        raise EditorialFailure(
            "Editorial process failed; inspect recorded execution events",
            state=known_state or "blocked",
            ambiguous=known_state is None,
        )

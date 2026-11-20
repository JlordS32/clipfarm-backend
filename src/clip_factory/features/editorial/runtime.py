import json
import os
import shutil
import subprocess
from pathlib import Path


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
    with events_path.open("w", encoding="utf-8") as events:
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
        try:
            _, errors = process.communicate(prompt, timeout=timeout_seconds)
        except BaseException:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        check=False,
                        capture_output=True,
                        timeout=15,
                    )
            finally:
                process.kill()
                process.communicate()
            raise
    if process.returncode:
        raise RuntimeError(
            f"Editorial process failed; inspect {events_path.name}: {errors[-1500:]}"
        )

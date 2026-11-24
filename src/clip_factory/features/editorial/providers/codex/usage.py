import json
import os
import subprocess
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import Any

from ...credentials import CredentialMode
from ...runtime import codex_command, stop_editorial_process, subscription_environment

APP_SERVER_TIMEOUT_SECONDS = 8
APP_SERVER_EXIT_TIMEOUT_SECONDS = 2
APP_SERVER_TREE_TIMEOUT_SECONDS = 5
INITIALIZE_ID = 1
RATE_LIMITS_ID = 2


def _read_responses(lines: Iterable[str], responses: Queue[dict[str, Any] | None]) -> None:
    try:
        for line in lines:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict) and message.get("id") in (INITIALIZE_ID, RATE_LIMITS_ID):
                responses.put(message)
    except OSError:
        pass
    finally:
        responses.put(None)


def _rate_limits(mode: CredentialMode) -> dict[str, Any]:
    command = codex_command(mode) + [
        "app-server",
        "--listen",
        "stdio://",
        "-c",
        'forced_login_method="chatgpt"',
        "-c",
        'model_provider="openai"',
        "-c",
        "mcp_servers={}",
    ]
    with subprocess.Popen(
        command,
        cwd=Path.home(),
        env=subscription_environment(mode),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        start_new_session=os.name != "nt",
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    ) as process:
        assert process.stdin is not None and process.stdout is not None
        stdin = process.stdin
        responses: Queue[dict[str, Any] | None] = Queue()
        reader = Thread(target=_read_responses, args=(process.stdout, responses), daemon=True)
        reader.start()

        def send(message: dict[str, Any]) -> None:
            stdin.write(json.dumps(message) + "\n")
            stdin.flush()

        def receive(expected_id: int) -> dict[str, Any]:
            result = responses.get(timeout=APP_SERVER_TIMEOUT_SECONDS)
            if result is None or result.get("id") != expected_id or "error" in result:
                raise ValueError("Codex app server could not read usage")
            payload = result.get("result")
            if not isinstance(payload, dict):
                raise TypeError("Codex app server returned invalid usage")
            return payload

        try:
            send(
                {
                    "id": INITIALIZE_ID,
                    "method": "initialize",
                    "params": {
                        "clientInfo": {"name": "clipfarm", "title": "ClipFarm", "version": "1"}
                    },
                }
            )
            receive(INITIALIZE_ID)
            send({"method": "initialized"})
            send({"id": RATE_LIMITS_ID, "method": "account/rateLimits/read"})
            return receive(RATE_LIMITS_ID)
        finally:
            if process.poll() is None:
                stop_editorial_process(
                    process,
                    process_group=True,
                    timeout_seconds=APP_SERVER_TREE_TIMEOUT_SECONDS,
                )
            reader.join(APP_SERVER_EXIT_TIMEOUT_SECONDS)


def read_usage(mode: CredentialMode) -> list[dict[str, Any]] | None:
    try:
        payload = _rate_limits(mode)
    except (Empty, OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError):
        return None
    windows = payload.get("rateLimits")
    if not isinstance(windows, dict):
        return None
    result = []
    for key in ("primary", "secondary"):
        window = windows.get(key)
        if not isinstance(window, dict):
            continue
        used = window.get("usedPercent")
        if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
            continue
        minutes = window.get("windowDurationMins")
        resets_at = window.get("resetsAt")
        try:
            reset = datetime.fromtimestamp(resets_at, UTC) if type(resets_at) is int else None
        except (OSError, OverflowError, ValueError):
            reset = None
        result.append(
            {
                "window": key,
                "used_percent": used,
                "window_minutes": minutes if type(minutes) is int and minutes > 0 else None,
                "resets_at": reset,
            }
        )
    return result

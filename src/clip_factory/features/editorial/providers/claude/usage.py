from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ...credentials import CredentialMode
from ...runtime import run_editorial
from .cli import print_command, read_events, user_message

USAGE_COMMAND = "usage"
USAGE_TIMEOUT_SECONDS = 12
MAX_SCOPE_LENGTH = 80
LIMIT_LABELS = {"session": "Current session", "weekly_all": "Weekly limit"}
SCOPE_TYPES = ("model", "surface")


def _reset_time(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            reset = datetime.fromisoformat(value)
        except ValueError:
            return None
        return reset if reset.tzinfo is not None else None
    return None


def _label(row: dict[str, Any]) -> str:
    kind = row.get("kind")
    if isinstance(kind, str) and kind in LIMIT_LABELS:
        return LIMIT_LABELS[kind]
    scope = row.get("scope")
    if isinstance(scope, dict):
        for key in SCOPE_TYPES:
            entry = scope.get(key)
            name = entry.get("display_name") if isinstance(entry, dict) else None
            if isinstance(name, str) and 0 < len(name) <= MAX_SCOPE_LENGTH and name.isprintable():
                return f"Weekly limit · {name}" if row.get("group") == "weekly" else name
    return "Weekly limit" if row.get("group") == "weekly" else "Usage limit"


def _windows(events: Path) -> list[dict[str, Any]] | None:
    report = None
    result = None
    for event in read_events(events):
        if event.get("type") == "assistant" and isinstance(event.get("usage_report"), dict):
            report = event["usage_report"]
        if event.get("type") == "result":
            if result is not None:
                return None
            result = event
    if (
        result is None
        or result.get("subtype") != "success"
        or result.get("is_error") is not False
        or result.get("local_command") != USAGE_COMMAND
        or report is None
    ):
        return None
    rate_limits = report.get("rate_limits")
    limits = rate_limits.get("limits") if isinstance(rate_limits, dict) else None
    if not isinstance(limits, list):
        return None
    windows = []
    for index, row in enumerate(limits):
        if not isinstance(row, dict):
            continue
        used = row.get("percent")
        if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
            continue
        windows.append(
            {
                "window": f"claude-{index}",
                "label": _label(row),
                "used_percent": used,
                "window_minutes": None,
                "resets_at": _reset_time(row.get("resets_at")),
            }
        )
    return windows


def read_usage(mode: CredentialMode) -> list[dict[str, Any]] | None:
    try:
        command, environment = print_command(mode)
        with TemporaryDirectory(prefix="clipfarm-claude-usage-") as temporary:
            directory = Path(temporary)
            events = directory / "usage.jsonl"
            run_editorial(
                command,
                user_message(f"/{USAGE_COMMAND}", client_composed=False),
                directory,
                events,
                USAGE_TIMEOUT_SECONDS,
                environment,
            )
            return _windows(events)
    except (OSError, ValueError, RuntimeError, TypeError):
        return None

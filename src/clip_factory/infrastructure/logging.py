"""Operational logging shared by the service commands and feature adapters."""

import logging
import os
import re
import sys
from typing import Any

_URL = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+")
# user:password@ in any URL, including database connection strings.
_USERINFO = re.compile(r"(://)[^/@\s]+@")
_SECRET = re.compile(r"(?i)(bearer\s+)\S+|((?:token|password|secret|authorization)\s*[=:]\s*)\S+")
_DEFAULT_LEVEL = "INFO"
# A local file path anywhere in a message, which Night Studio must not be shown.
_LOCAL_PATH = re.compile(r"(?:^|\s)/[^\s/]+/|[A-Za-z]:[\\/]")
_RESET = "\033[0m"
_DIM = "\033[2m"
_LEVEL_COLOR = {
    logging.DEBUG: "\033[2m",
    logging.INFO: "\033[36m",
    logging.WARNING: "\033[33;1m",
    logging.ERROR: "\033[31;1m",
    logging.CRITICAL: "\033[31;1m",
}


class EventFormatter(logging.Formatter):
    """Time, level, and the event name. Color is used only when stderr is a terminal."""

    def __init__(self, *, colored: bool) -> None:
        super().__init__()
        self.colored = colored

    def format(self, record: logging.LogRecord) -> str:
        stamp = self.formatTime(record, "%H:%M:%S")
        message = record.getMessage()
        if self.colored:
            color = _LEVEL_COLOR.get(record.levelno, "")
            line = f"{_DIM}{stamp}{_RESET} {color}{record.levelname} {message}{_RESET}"
        else:
            line = f"{stamp} {record.levelname} {message}"
        if record.exc_info:
            # Tracebacks keep their shape, but credentials in exception text are still removed.
            line = f"{line}\n{redact_credentials(self.formatException(record.exc_info))}"
        return line


def configure_logging() -> None:
    """Send operational notes to stderr. CLIPFARM_LOG_LEVEL overrides the default INFO."""
    name = os.environ.get("CLIPFARM_LOG_LEVEL", _DEFAULT_LEVEL).upper()
    level: Any = getattr(logging, name, None)
    if not isinstance(level, int):
        level = logging.INFO
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(EventFormatter(colored=sys.stderr.isatty()))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # The HTTP clients log every request URL at INFO, and some platforms put tokens or signed uploads in it.
    for noisy in ("httpx", "httpx2", "httpcore"):
        logging.getLogger(noisy).setLevel(max(level, logging.WARNING))


def _redact(match: re.Match[str]) -> str:
    return (match.group(1) or match.group(2)) + "[redacted]"


def redact_credentials(text: str) -> str:
    """Text with URL user information and credential values removed, layout untouched."""
    return _SECRET.sub(_redact, _USERINFO.sub(r"\1[redacted]@", text))


def scrub_text(text: str, limit: int = 300) -> str:
    """One line, without signed URL queries or credential values."""
    collapsed = " ".join(text.split())
    collapsed = _URL.sub(lambda match: match.group(0).split("?", 1)[0], collapsed)
    collapsed = redact_credentials(collapsed)
    if len(collapsed) > limit:
        return collapsed[: limit - 3] + "..."
    return collapsed


def scrub_error(error: BaseException, limit: int = 300) -> str:
    from pydantic import ValidationError

    if isinstance(error, ValidationError):
        return f"{error.error_count()} validation error(s)"
    return scrub_text(str(error), limit) or type(error).__name__


def log_event(logger: logging.Logger, level: int, event: str, **fields: object) -> None:
    """One greppable line: the event name, then key=value fields. Exceptions are scrubbed."""
    cause = None
    parts = [event]
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, BaseException):
            cause = value
        rendered = _render_field(value)
        if rendered:
            parts.append(f"{key}={rendered}")
    logger.log(level, " ".join(parts), exc_info=cause if level >= logging.ERROR else None)


def _render_field(value: object) -> str:
    text = scrub_error(value) if isinstance(value, BaseException) else scrub_text(str(value))
    if not text:
        return ""
    if any(character.isspace() for character in text) or any(mark in text for mark in "=\"'"):
        return '"' + text.replace('"', "'") + '"'
    return text


def owner_reason(error: BaseException, fallback: str) -> str:
    """A short sentence safe to return to Night Studio. Paths stay in the log."""
    text = scrub_error(error, limit=180)
    if (
        not text
        or text == type(error).__name__
        or text.endswith("validation error(s)")
        or "\\" in text
        or _LOCAL_PATH.search(text)
        or "://" in text
    ):
        return fallback
    return text if text.endswith((".", "!", "?")) else f"{text}."

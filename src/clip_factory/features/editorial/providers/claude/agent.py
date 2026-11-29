import base64
import json
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ...accounts import CLAUDE_PROVIDER, EDITORIAL_ACCOUNTS
from ...contracts import (
    RECORDING_NAME_TASK,
    Decision,
    EvidencePacket,
    PreviewAssessment,
    RecordingName,
)
from ...credentials import CredentialMode
from ...instructions import EDITORIAL_INSTRUCTIONS, selection_task
from ...models import CLAUDE_MODELS, CLAUDE_RUNTIME
from ...runtime import EditorialBudgetExhausted, EditorialFailure, FailureState, run_editorial
from .cli import STRUCTURED_OUTPUT_TOOL, content_blocks, print_command, read_events, user_message

DEFAULT_CALL_BUDGET = 3
CALL_TIMEOUT_SECONDS = 180
MAX_TURNS = "2"
MAX_FRAME_BYTES = 5 * 1024 * 1024
IMAGE_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
API_FAILURE_STATES: dict[int, FailureState] = {
    401: "auth_required",
    403: "blocked",
    404: "blocked",
    429: "waiting_quota",
}
ASSISTANT_FAILURE_STATES: dict[str, FailureState] = {
    "authentication_failed": "auth_required",
    "rate_limit": "waiting_quota",
}
MESSAGE_CONTENT_TYPES = {"text", "thinking", "redacted_thinking", "image"}


def packet_content(packet: EvidencePacket, task: str) -> list[dict[str, Any]]:
    """The packet as Messages API content: the task and packet JSON, then each sampled frame as an image."""
    payload = packet.model_dump(mode="json")
    frames = payload["frames"]
    images = []
    for frame in frames:
        path = Path(frame.pop("file"))
        with path.open("rb") as image:
            data = image.read(MAX_FRAME_BYTES + 1)
        media_type = next(
            (kind for header, kind in IMAGE_TYPES.items() if data.startswith(header)), None
        )
        if media_type is None or len(data) > MAX_FRAME_BYTES:
            raise ValueError("Editorial frame must be a JPEG or PNG within the size limit")
        images.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": base64.b64encode(data).decode("ascii"),
                },
            }
        )
    text = {"type": "text", "text": task + "\nPACKET:\n" + json.dumps(payload)}
    return [text, *images]


def _message(packet: EvidencePacket, task: str) -> str:
    return user_message(packet_content(packet, task))


def _failure_state(event: dict[str, Any]) -> FailureState | None:
    if event.get("type") == "assistant":
        error = event.get("error")
        return ASSISTANT_FAILURE_STATES.get(error) if isinstance(error, str) else None
    if event.get("type") == "result":
        status = event.get("api_error_status")
        if type(status) is int:
            return API_FAILURE_STATES.get(status)
    return None


def _reported_failure(path: Path) -> FailureState | None:
    with suppress(OSError, ValueError, TypeError):
        failure_state = None
        for event in _validated_events(path):
            failure_state = _failure_state(event) or failure_state
        return failure_state
    return None


def _validated_events(path: Path) -> Iterator[dict[str, Any]]:
    structured_tool_ids: set[str] = set()
    for event in read_events(path):
        if event.get("parent_tool_use_id") is not None:
            raise ValueError("Claude Code reported a delegated tool call")
        if event.get("permission_denials") or event.get("local_command"):
            raise ValueError("Claude Code reported unexpected editorial activity")
        if (
            event.get("type") == "system"
            and event.get("subtype") == "init"
            and any(tool != STRUCTURED_OUTPUT_TOOL for tool in event.get("tools", []))
        ):
            raise ValueError("Claude Code exposed an unexpected tool")
        for block in content_blocks(event):
            kind = block.get("type")
            if kind == "tool_use":
                if block.get("name") != STRUCTURED_OUTPUT_TOOL or not isinstance(
                    block.get("id"), str
                ):
                    raise ValueError("Claude Code reported unexpected tool use")
                structured_tool_ids.add(block["id"])
            elif kind == "tool_result":
                if block.get("tool_use_id") not in structured_tool_ids:
                    raise ValueError("Claude Code reported an unexpected tool result")
            elif kind not in MESSAGE_CONTENT_TYPES:
                raise ValueError("Claude Code reported unexpected message content")
        yield event


def _result(path: Path, metadata: dict[str, object]) -> object:
    result: dict[str, Any] | None = None
    failure_state = None
    for event in _validated_events(path):
        failure_state = _failure_state(event) or failure_state
        if event.get("type") == "result":
            if result is not None:
                raise ValueError("Claude Code reported multiple editorial results")
            result = event
    if result is None:
        raise EditorialFailure("Claude completion was not observed", ambiguous=True)
    usage = result.get("usage")
    if isinstance(usage, dict):
        metadata["usage"] = {
            key: usage[key]
            for key in TOKEN_FIELDS
            if type(usage.get(key)) is int and usage[key] >= 0
        }
    if failure_state:
        raise EditorialFailure(
            "Claude rejected the editorial request", state=failure_state, ambiguous=False
        )
    if result.get("subtype") != "success" or result.get("is_error") is not False:
        raise EditorialFailure("Claude editorial failed", ambiguous=True)
    return result.get("structured_output")


class ClaudeAgent:
    def __init__(
        self,
        model: str,
        max_calls: int = DEFAULT_CALL_BUDGET,
        timeout_seconds: int = CALL_TIMEOUT_SECONDS,
        *,
        credential_mode: CredentialMode | None = None,
    ) -> None:
        self.model = model
        self.max_calls = max_calls
        self.timeout_seconds = timeout_seconds
        self.credential_mode = credential_mode
        self.calls = 0
        self.executions: list[dict[str, object]] = []

    def select(
        self, packet: EvidencePacket, directory: str, *, owner_note: str | None = None
    ) -> Decision:
        return self._invoke(packet, selection_task(owner_note), Decision, Path(directory))

    def assess(
        self, packet: EvidencePacket, decision: Decision, directory: str
    ) -> PreviewAssessment:
        return self._invoke(
            packet,
            "Assess preview of edit: " + decision.model_dump_json(),
            PreviewAssessment,
            Path(directory),
        )

    def name_recording(self, packet: EvidencePacket, directory: str) -> RecordingName:
        return self._invoke(packet, RECORDING_NAME_TASK, RecordingName, Path(directory))

    def _invoke[Response: BaseModel](
        self, packet: EvidencePacket, task: str, schema: type[Response], directory: Path
    ) -> Response:
        if self.calls >= self.max_calls:
            raise EditorialBudgetExhausted("Editorial invocation budget exhausted")
        status = EDITORIAL_ACCOUNTS[CLAUDE_PROVIDER].status(self.credential_mode)
        if self.model not in CLAUDE_MODELS or not status.version_matches:
            raise EditorialFailure(
                "Claude editorial requires a supported model and pinned CLI", ambiguous=False
            )
        if not status.signed_in:
            raise EditorialFailure(
                "Claude subscription sign-in required", state="auth_required", ambiguous=False
            )
        number = self.calls + 1
        try:
            prompt = _message(packet, task)
            response_schema = json.dumps(schema.model_json_schema(), separators=(",", ":"))
            directory.mkdir(parents=True, exist_ok=True)
            (directory / f"schema-{number}.json").write_text(response_schema, encoding="utf-8")
            command, environment = print_command(self.credential_mode)
            command += [
                "--model",
                self.model,
                "--max-turns",
                MAX_TURNS,
                "--disable-slash-commands",
                "--system-prompt",
                EDITORIAL_INSTRUCTIONS,
                "--json-schema",
                response_schema,
            ]
        except (OSError, ValueError, RuntimeError) as error:
            raise EditorialFailure("Claude editorial preflight failed", ambiguous=False) from error
        self.calls = number
        events_path = directory / f"events-{number}.jsonl"
        started = time.monotonic()
        metadata: dict[str, object] = {
            "model": self.model,
            "runtime_policy": CLAUDE_RUNTIME,
            "prompt_version": "editorial-v2",
            "call": number,
            "events_file": events_path.name,
        }
        try:
            run_editorial(
                command,
                prompt,
                directory,
                events_path,
                self.timeout_seconds,
                environment,
                failure_report=_reported_failure,
            )
            try:
                return schema.model_validate(_result(events_path, metadata))
            except (OSError, ValueError, TypeError) as error:
                raise EditorialFailure(
                    "Claude editorial result is invalid", ambiguous=True
                ) from error
        except EditorialFailure as error:
            metadata["failure"] = {"state": error.state, "ambiguous": error.ambiguous}
            raise
        finally:
            metadata["elapsed_seconds"] = round(time.monotonic() - started, 3)
            self.executions.append(metadata)
            with suppress(OSError):
                (directory / f"execution-{number}.json").write_text(
                    json.dumps(metadata, indent=2), encoding="utf-8"
                )

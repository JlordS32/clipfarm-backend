"""The editor through the Anthropic API with the owner's own key, billed per token."""

import json
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from ...contracts import (
    RECORDING_NAME_TASK,
    Decision,
    EvidencePacket,
    PreviewAssessment,
    RecordingName,
)
from ...instructions import EDITORIAL_INSTRUCTIONS, selection_task
from ...models import ANTHROPIC_API_PROVIDER, ANTHROPIC_API_RUNTIME, anthropic_api_model
from ...runtime import EditorialBudgetExhausted, EditorialFailure
from ..claude.agent import packet_content

DEFAULT_CALL_BUDGET = 3
CALL_TIMEOUT_SECONDS = 180
# Thinking shares this budget on models where it is always on; the decision itself is small.
MAX_OUTPUT_TOKENS = 8192
PROMPT_VERSION = "editorial-v2"
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)
ClientFactory = Callable[[str, float], Any]


# The SDK is imported where it is used: it takes seconds to load, and every stage process
# (most of which never call the API) would otherwise pay for it at startup.


def default_client(api_key: str, timeout: float) -> Any:
    import anthropic

    # One SDK retry covers a dropped connection; stage retries own anything longer.
    return anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=1)


def failure_for(error: Exception) -> EditorialFailure:
    """Map an SDK error to the queue's failure states. Ambiguous means the call may have been billed."""
    import anthropic

    if isinstance(error, anthropic.AuthenticationError):
        return EditorialFailure(
            "Anthropic refused the API key", state="auth_required", ambiguous=False
        )
    if isinstance(error, anthropic.RateLimitError):
        return EditorialFailure(
            "Anthropic rate limit reached", state="waiting_quota", ambiguous=False
        )
    if isinstance(error, anthropic.BadRequestError) and "credit balance" in str(error).lower():
        return EditorialFailure(
            "Anthropic credit balance is too low", state="waiting_quota", ambiguous=False
        )
    if isinstance(
        error, (anthropic.PermissionDeniedError, anthropic.NotFoundError, anthropic.BadRequestError)
    ):
        return EditorialFailure("Anthropic rejected the editorial request", ambiguous=False)
    return EditorialFailure("Anthropic editorial call did not complete", ambiguous=True)


class AnthropicApiAgent:
    def __init__(
        self,
        model: str,
        api_key: Callable[[], str | None],
        max_calls: int = DEFAULT_CALL_BUDGET,
        timeout_seconds: int = CALL_TIMEOUT_SECONDS,
        client_factory: ClientFactory = default_client,
        guard: Callable[[str], None] | None = None,
        record: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.max_calls = max_calls
        self.timeout_seconds = timeout_seconds
        self.client_factory = client_factory
        # Spend controls: guard refuses a call over the monthly limit; record counts what each call used.
        self.guard = guard
        self.record = record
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
        try:
            name = anthropic_api_model(self.model)
            key = self.api_key()
            content = packet_content(packet, task)
        except (OSError, ValueError, RuntimeError) as error:
            raise EditorialFailure(
                "Anthropic editorial preflight failed", ambiguous=False
            ) from error
        if name is None:
            raise EditorialFailure(
                "Anthropic editorial requires an api:anthropic/ model", ambiguous=False
            )
        if not key:
            raise EditorialFailure(
                "Anthropic API key is not saved or cannot be read",
                state="auth_required",
                ambiguous=False,
            )
        if self.guard is not None:
            self.guard(ANTHROPIC_API_PROVIDER)
        self.calls += 1
        number = self.calls
        directory.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        metadata: dict[str, object] = {
            "model": self.model,
            "runtime_policy": ANTHROPIC_API_RUNTIME,
            "prompt_version": PROMPT_VERSION,
            "call": number,
        }
        import anthropic

        try:
            try:
                response = self.client_factory(key, float(self.timeout_seconds)).messages.parse(
                    model=name,
                    max_tokens=MAX_OUTPUT_TOKENS,
                    system=EDITORIAL_INSTRUCTIONS,
                    messages=[{"role": "user", "content": content}],
                    output_format=schema,
                )
            except anthropic.APIError as error:
                raise failure_for(error) from None
            except ValidationError as error:
                raise EditorialFailure(
                    "Anthropic editorial result is invalid", ambiguous=True
                ) from error
            metadata["request_id"] = getattr(response, "_request_id", None)
            metadata["stop_reason"] = response.stop_reason
            usage = response.usage
            metadata["usage"] = {
                field: value
                for field in TOKEN_FIELDS
                if isinstance(value := getattr(usage, field, None), int)
            }
            if self.record is not None:
                self.record(ANTHROPIC_API_PROVIDER, metadata["usage"])  # type: ignore[arg-type]
            if response.stop_reason == "refusal":
                raise EditorialFailure("Anthropic declined the editorial request", ambiguous=False)
            parsed = response.parsed_output
            if parsed is None:
                raise EditorialFailure("Anthropic editorial result is invalid", ambiguous=True)
            # Validated again here so code, not the SDK, has the last word on the proposal.
            return schema.model_validate(parsed.model_dump())
        except EditorialFailure as error:
            metadata["failure"] = {"state": error.state, "ambiguous": error.ambiguous}
            raise
        finally:
            metadata["elapsed_seconds"] = round(time.monotonic() - started, 3)
            self.executions.append(metadata)
            with suppress(OSError):
                (directory / f"execution-{number}.json").write_text(
                    json.dumps(metadata, indent=2, default=str), encoding="utf-8"
                )

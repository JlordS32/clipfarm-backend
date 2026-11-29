"""The editor through OpenAI's chat completions API: OpenAI itself, OpenRouter, or an OpenAI-compatible server."""

import json
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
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
from ...models import ApiFamily, api_model
from ...runtime import EditorialBudgetExhausted, EditorialFailure
from ..claude.agent import packet_content

DEFAULT_CALL_BUDGET = 3
CALL_TIMEOUT_SECONDS = 180
MAX_OUTPUT_TOKENS = 8192
PROMPT_VERSION = "editorial-v2"
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
# Local servers often need no key, but the SDK requires one to be set.
UNUSED_KEY = "unused"
# Some compatible models wrap their JSON in a Markdown fence despite the response format.
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.DOTALL)
# Checked before each call; it raises when the provider's monthly allowance is spent.
SpendGuard = Callable[[str], None]
UsageRecorder = Callable[[str, dict[str, Any]], None]
ClientFactory = Callable[[str, str, float], Any]


@dataclass(frozen=True)
class Endpoint:
    base_url: str
    api_key: str
    # OpenAI's reasoning models reject max_tokens; many compatible servers only know it.
    token_parameter: str


def endpoint_for(family: ApiFamily, credentials: dict[str, str]) -> Endpoint:
    if family.group == "openai":
        return Endpoint(OPENAI_BASE_URL, credentials["api_key"], "max_completion_tokens")
    if family.group == "openrouter":
        return Endpoint(OPENROUTER_BASE_URL, credentials["api_key"], "max_completion_tokens")
    return Endpoint(credentials["base_url"], credentials.get("api_key") or UNUSED_KEY, "max_tokens")


def default_client(base_url: str, api_key: str, timeout: float) -> Any:
    # Imported on use: the SDK takes most of a second to load, which every stage process would pay.
    import openai

    return openai.OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=1)


def chat_parts(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Messages API content blocks as chat completion parts: text stays text, images become data URLs."""
    parts: list[dict[str, Any]] = []
    for block in blocks:
        if block["type"] == "image":
            source = block["source"]
            url = f"data:{source['media_type']};base64,{source['data']}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
        else:
            parts.append({"type": "text", "text": block["text"]})
    return parts


def failure_for(error: Exception, label: str) -> EditorialFailure:
    """Map an SDK error to the queue's failure states. Ambiguous means the call may have been billed."""
    import openai

    if isinstance(error, openai.AuthenticationError):
        return EditorialFailure(
            f"{label} refused the API key", state="auth_required", ambiguous=False
        )
    if isinstance(error, openai.RateLimitError):
        return EditorialFailure(
            f"{label} rate limit or quota reached", state="waiting_quota", ambiguous=False
        )
    # OpenRouter answers an empty credit balance with 402 Payment Required.
    if isinstance(error, openai.APIStatusError) and error.status_code == 402:
        return EditorialFailure(
            f"{label} credit balance is too low", state="waiting_quota", ambiguous=False
        )
    if isinstance(
        error, (openai.PermissionDeniedError, openai.NotFoundError, openai.BadRequestError)
    ):
        return EditorialFailure(f"{label} rejected the editorial request", ambiguous=False)
    return EditorialFailure(f"{label} editorial call did not complete", ambiguous=True)


def _usage(response: Any) -> dict[str, Any]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    found: dict[str, Any] = {}
    for source, target in (
        ("prompt_tokens", "input_tokens"),
        ("completion_tokens", "output_tokens"),
    ):
        value = getattr(usage, source, None)
        if isinstance(value, int):
            found[target] = value
    # OpenRouter reports the charge in US dollars alongside the token counts.
    cost = (getattr(usage, "model_extra", None) or {}).get("cost")
    if isinstance(cost, (int, float)) and cost >= 0:
        found["cost_usd"] = float(cost)
    return found


class OpenAiApiAgent:
    def __init__(
        self,
        model: str,
        credentials: Callable[[], dict[str, str] | None],
        max_calls: int = DEFAULT_CALL_BUDGET,
        timeout_seconds: int = CALL_TIMEOUT_SECONDS,
        client_factory: ClientFactory = default_client,
        guard: SpendGuard | None = None,
        record: UsageRecorder | None = None,
    ) -> None:
        self.model = model
        self.credentials = credentials
        self.max_calls = max_calls
        self.timeout_seconds = timeout_seconds
        self.client_factory = client_factory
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
            found = api_model(self.model)
            if found is None or found[0].group == "anthropic":
                raise ValueError("Not an OpenAI-compatible API model")
            family, name = found
            credentials = self.credentials()
            parts = chat_parts(packet_content(packet, task))
        except (OSError, ValueError, RuntimeError) as error:
            raise EditorialFailure("API editorial preflight failed", ambiguous=False) from error
        if not credentials:
            raise EditorialFailure(
                f"{family.label} credentials are not saved or cannot be read",
                state="auth_required",
                ambiguous=False,
            )
        if self.guard is not None:
            self.guard(family.provider)
        endpoint = endpoint_for(family, credentials)
        self.calls += 1
        number = self.calls
        directory.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        metadata: dict[str, object] = {
            "model": self.model,
            "runtime_policy": family.runtime,
            "prompt_version": PROMPT_VERSION,
            "call": number,
        }
        import openai

        try:
            try:
                response = self.client_factory(
                    endpoint.base_url, endpoint.api_key, float(self.timeout_seconds)
                ).chat.completions.create(
                    model=name,
                    messages=[
                        {"role": "system", "content": EDITORIAL_INSTRUCTIONS},
                        {"role": "user", "content": parts},
                    ],
                    response_format={
                        "type": "json_schema",
                        "json_schema": {
                            "name": schema.__name__,
                            "schema": schema.model_json_schema(),
                        },
                    },
                    **{endpoint.token_parameter: MAX_OUTPUT_TOKENS},
                )
            except openai.APIError as error:
                raise failure_for(error, family.label) from None
            usage = _usage(response)
            metadata["usage"] = usage
            metadata["request_id"] = getattr(response, "_request_id", None) or getattr(
                response, "id", None
            )
            if self.record is not None and usage:
                self.record(family.provider, usage)
            choice = response.choices[0] if response.choices else None
            message = choice.message if choice else None
            metadata["finish_reason"] = choice.finish_reason if choice else None
            if message is not None and getattr(message, "refusal", None):
                raise EditorialFailure(
                    f"{family.label} declined the editorial request", ambiguous=False
                )
            if (
                message is None
                or not message.content
                or (choice and choice.finish_reason == "length")
            ):
                raise EditorialFailure(
                    f"{family.label} editorial result is incomplete", ambiguous=True
                )
            text = message.content.strip()
            text = fenced.group(1) if (fenced := _FENCE.match(text)) else text
            try:
                return schema.model_validate_json(text)
            except (ValidationError, ValueError) as error:
                raise EditorialFailure(
                    f"{family.label} editorial result is invalid", ambiguous=True
                ) from error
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

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx2

from clip_factory.features.credentials import SecretRefused
from clip_factory.features.editorial import (
    ANTHROPIC_API_RUNTIME,
    RUNTIME_POLICY_VERSION,
    AnthropicApiAgent,
    EditorialBudgetExhausted,
    EditorialFailure,
    EvidencePacket,
    anthropic_checker,
    editorial_runtime_for_model,
)
from clip_factory.features.editorial.contracts import Decision, RecordingName

MODEL = "api:anthropic/claude-sonnet-5-5"


def error(kind: type[anthropic.APIStatusError], status: int, message: str = "error") -> Exception:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return kind(message, response=httpx2.Response(status, request=request), body=None)


class FakeClient:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []
        self.messages = self

    def parse(self, **request: Any) -> Any:
        self.calls.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class AnthropicApiAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        frame = root / "frame.jpg"
        frame.write_bytes(b"\xff\xd8\xff" + b"0" * 32)
        self.packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=1000,
            source_credit={},
            transcript=[],
            candidates=[],
            frames=[{"id": "frame-one", "timestamp_ms": 0, "file": str(frame)}],
        )
        self.work = str(root / "work")

    def tearDown(self) -> None:
        self.folder.cleanup()

    def agent(
        self, outcome: Any, key: str | None = "sk-test"
    ) -> tuple[AnthropicApiAgent, FakeClient]:
        client = FakeClient(outcome)
        return AnthropicApiAgent(MODEL, lambda: key, client_factory=lambda k, t: client), client

    def test_runtime_selection_for_api_models(self) -> None:
        self.assertEqual(
            editorial_runtime_for_model(MODEL, RUNTIME_POLICY_VERSION), ANTHROPIC_API_RUNTIME
        )
        self.assertEqual(
            editorial_runtime_for_model("gpt-5.6-sol", ANTHROPIC_API_RUNTIME),
            RUNTIME_POLICY_VERSION,
        )
        for bad in ("api:anthropic/../x", "api:mystery/model"):
            with self.assertRaises(ValueError):
                editorial_runtime_for_model(bad, RUNTIME_POLICY_VERSION)

    def test_missing_key_fails_without_calling_the_api(self) -> None:
        agent, client = self.agent(None, key=None)
        with self.assertRaises(EditorialFailure) as raised:
            agent.select(self.packet, self.work)
        self.assertEqual(raised.exception.state, "auth_required")
        self.assertEqual(client.calls, [])

    def test_errors_map_to_queue_states(self) -> None:
        cases = [
            (error(anthropic.AuthenticationError, 401), "auth_required", False),
            (error(anthropic.RateLimitError, 429), "waiting_quota", False),
            (
                error(anthropic.BadRequestError, 400, "Your credit balance is too low"),
                "waiting_quota",
                False,
            ),
            (error(anthropic.InternalServerError, 500), "blocked", True),
        ]
        for outcome, state, ambiguous in cases:
            agent, _ = self.agent(outcome)
            with self.assertRaises(EditorialFailure) as raised:
                agent.select(self.packet, self.work)
            self.assertEqual(
                (raised.exception.state, raised.exception.ambiguous), (state, ambiguous)
            )

    def test_a_refusal_or_missing_output_is_not_an_edit(self) -> None:
        usage = SimpleNamespace(input_tokens=10, output_tokens=2)
        for stop, parsed, ambiguous in (("refusal", None, False), ("end_turn", None, True)):
            agent, _ = self.agent(
                SimpleNamespace(stop_reason=stop, parsed_output=parsed, usage=usage)
            )
            with self.assertRaises(EditorialFailure) as raised:
                agent.select(self.packet, self.work)
            self.assertEqual(raised.exception.ambiguous, ambiguous)

    def test_the_request_sends_frames_and_the_schema_and_respects_the_budget(self) -> None:
        agent, client = self.agent(error(anthropic.InternalServerError, 500))
        agent.max_calls = 1
        with self.assertRaises(EditorialFailure):
            agent.select(self.packet, self.work)
        request = client.calls[0]
        self.assertEqual(request["model"], "claude-sonnet-5-5")
        self.assertIs(request["output_format"], Decision)
        self.assertEqual(
            [block["type"] for block in request["messages"][0]["content"]], ["text", "image"]
        )
        with self.assertRaises(EditorialBudgetExhausted):
            agent.select(self.packet, self.work)
        self.assertEqual(len(client.calls), 1)

    def test_naming_a_recording_asks_for_one_short_name(self) -> None:
        agent, client = self.agent(error(anthropic.InternalServerError, 500))
        with self.assertRaises(EditorialFailure):
            agent.name_recording(self.packet, self.work)
        request = client.calls[0]
        self.assertIs(request["output_format"], RecordingName)
        self.assertIn("Name this stream recording", request["messages"][0]["content"][0]["text"])


class AnthropicCheckerTests(unittest.TestCase):
    def client(self, models: Any) -> Any:
        def listing(**_: Any) -> Any:
            if isinstance(models, Exception):
                raise models
            return models

        return SimpleNamespace(models=SimpleNamespace(list=listing))

    def test_only_models_with_images_and_structured_output_are_offered(self) -> None:
        yes = {"supported": True}
        models = [
            SimpleNamespace(
                id="claude-sonnet-5-5",
                display_name="Claude Sonnet 5.5",
                capabilities={"image_input": yes, "structured_outputs": yes},
            ),
            SimpleNamespace(
                id="claude-text",
                display_name="Text only",
                capabilities={"image_input": {"supported": False}, "structured_outputs": yes},
            ),
        ]
        outcome = anthropic_checker(lambda key: self.client(models))({"api_key": "sk-test"})
        self.assertIn(MODEL, outcome.managed["models"].value)
        self.assertNotIn("claude-text", outcome.managed["models"].value)
        with self.assertRaises(SecretRefused):
            anthropic_checker(lambda key: self.client(models[1:]))({"api_key": "sk-test"})
        with self.assertRaises(SecretRefused) as raised:
            anthropic_checker(lambda key: self.client(error(anthropic.AuthenticationError, 401)))(
                {"api_key": "sk-x"}
            )
        self.assertEqual(str(raised.exception), "Anthropic refused this API key")


if __name__ == "__main__":
    unittest.main()

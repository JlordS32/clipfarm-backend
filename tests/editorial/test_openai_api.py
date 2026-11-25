import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.error import HTTPError

import httpx2
import openai

from clip_factory.features.credentials import SecretRefused
from clip_factory.features.editorial import (
    API_FAMILIES,
    RUNTIME_POLICY_VERSION,
    EditorialFailure,
    EvidencePacket,
    OpenAiApiAgent,
    compatible_checker,
    editorial_runtime_for_model,
    openai_checker,
    openrouter_checker,
)

DECISION = {
    "packet_id": "fixture",
    "disposition": "keep",
    "reason": "Big reaction",
    "start_ms": 0,
    "end_ms": 900,
    "title": "Roof landing",
    "caption": "",
    "layout": "blur",
    "evidence_ids": ["frame-one"],
    "concerns": [],
}


def error(kind: type[openai.APIStatusError], status: int) -> Exception:
    request = httpx2.Request("POST", "https://api.openai.com/v1/chat/completions")
    return kind("error", response=httpx2.Response(status, request=request), body=None)


def completion(
    content: str | None, finish: str = "stop", refusal: str | None = None, cost: float | None = None
) -> Any:
    usage = SimpleNamespace(
        prompt_tokens=120, completion_tokens=30, model_extra={"cost": cost} if cost else {}
    )
    message = SimpleNamespace(content=content, refusal=refusal)
    return SimpleNamespace(
        id="req", choices=[SimpleNamespace(message=message, finish_reason=finish)], usage=usage
    )


class FakeClient:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.requests: list[dict[str, Any]] = []
        self.created: list[tuple[str, str]] = []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **request: Any) -> Any:
        self.requests.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class OpenAiApiAgentTests(unittest.TestCase):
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
        self.recorded: list[tuple[str, dict[str, Any]]] = []

    def tearDown(self) -> None:
        self.folder.cleanup()

    def agent(
        self, model: str, outcome: Any, credentials: dict[str, str] | None = None, guard: Any = None
    ) -> tuple[OpenAiApiAgent, FakeClient]:
        client = FakeClient(outcome)

        def factory(base_url: str, key: str, timeout: float) -> FakeClient:
            client.created.append((base_url, key))
            return client

        given = credentials if credentials is not None else {"api_key": "sk-test"}
        agent = OpenAiApiAgent(
            model,
            lambda: given or None,
            client_factory=factory,
            guard=guard,
            record=lambda provider, usage: self.recorded.append((provider, usage)),
        )
        return agent, client

    def test_runtimes_for_each_family(self) -> None:
        for model, family in (
            ("api:openai/gpt-5.5", "openai"),
            ("api:openrouter/google/gemini-3-pro", "openrouter"),
            ("api:compatible/llama3.2-vision:11b", "compatible"),
        ):
            self.assertEqual(
                editorial_runtime_for_model(model, RUNTIME_POLICY_VERSION),
                API_FAMILIES[family].runtime,
            )
        with self.assertRaises(ValueError):
            editorial_runtime_for_model("api:openrouter/no-vendor", RUNTIME_POLICY_VERSION)

    def test_a_valid_reply_becomes_a_decision_and_usage_is_recorded(self) -> None:
        agent, client = self.agent(
            "api:openrouter/google/gemini-3-pro",
            completion("```json\n" + json.dumps(DECISION) + "\n```", cost=0.0042),
        )
        decision = agent.select(self.packet, self.work)
        self.assertEqual(decision.title, "Roof landing")
        self.assertEqual(client.created, [("https://openrouter.ai/api/v1", "sk-test")])
        request = client.requests[0]
        self.assertEqual(request["model"], "google/gemini-3-pro")
        self.assertIn("max_completion_tokens", request)
        self.assertEqual(request["response_format"]["json_schema"]["name"], "Decision")
        self.assertEqual(
            [part["type"] for part in request["messages"][1]["content"]], ["text", "image_url"]
        )
        self.assertTrue(
            request["messages"][1]["content"][1]["image_url"]["url"].startswith(
                "data:image/jpeg;base64,"
            )
        )
        self.assertEqual(
            self.recorded,
            [("openrouter-api", {"input_tokens": 120, "output_tokens": 30, "cost_usd": 0.0042})],
        )

    def test_compatible_servers_use_their_base_url_and_max_tokens(self) -> None:
        agent, client = self.agent(
            "api:compatible/llava",
            completion(json.dumps(DECISION)),
            {"base_url": "http://localhost:11434/v1", "api_key": ""},
        )
        agent.select(self.packet, self.work)
        self.assertEqual(client.created, [("http://localhost:11434/v1", "unused")])
        self.assertIn("max_tokens", client.requests[0])

    def test_failures_map_to_queue_states(self) -> None:
        cases = [
            (error(openai.AuthenticationError, 401), "auth_required", False),
            (error(openai.RateLimitError, 429), "waiting_quota", False),
            (error(openai.APIStatusError, 402), "waiting_quota", False),
            (error(openai.InternalServerError, 500), "blocked", True),
            (completion(None, refusal="No."), "blocked", False),
            (completion("{}", finish="length"), "blocked", True),
            (completion('{"packet_id": "fixture"}'), "blocked", True),
        ]
        for outcome, state, ambiguous in cases:
            agent, _ = self.agent("api:openai/gpt-5.5", outcome)
            with self.assertRaises(EditorialFailure) as raised:
                agent.select(self.packet, self.work)
            self.assertEqual(
                (raised.exception.state, raised.exception.ambiguous), (state, ambiguous), outcome
            )

    def test_missing_credentials_and_the_spend_guard_stop_before_any_call(self) -> None:
        agent, client = self.agent(
            "api:openai/gpt-5.5", completion(json.dumps(DECISION)), credentials={}
        )
        with self.assertRaises(EditorialFailure) as raised:
            agent.select(self.packet, self.work)
        self.assertEqual(raised.exception.state, "auth_required")

        def over_limit(provider: str) -> None:
            raise EditorialFailure(
                "Monthly API token limit reached", state="waiting_quota", ambiguous=False
            )

        agent, client = self.agent(
            "api:openai/gpt-5.5", completion(json.dumps(DECISION)), guard=over_limit
        )
        with self.assertRaises(EditorialFailure) as raised:
            agent.select(self.packet, self.work)
        self.assertEqual(raised.exception.state, "waiting_quota")
        self.assertEqual(client.requests, [])


class CheckerTests(unittest.TestCase):
    def test_openai_offers_chat_models_only(self) -> None:
        listing = [
            SimpleNamespace(id=name)
            for name in (
                "gpt-5.5",
                "gpt-4o-audio-preview",
                "text-embedding-3-large",
                "o4-mini",
                "dall-e-3",
            )
        ]
        client = SimpleNamespace(models=SimpleNamespace(list=lambda: listing))
        outcome = openai_checker(lambda base, key, timeout: client)({"api_key": "sk-test"})
        ids = [item["id"] for item in json.loads(outcome.managed["models"].value)]
        self.assertEqual(ids, ["api:openai/gpt-5.5", "api:openai/o4-mini"])

    def test_openrouter_proves_the_key_then_filters_by_capability(self) -> None:
        listing = {
            "data": [
                {
                    "id": "google/gemini-3-pro",
                    "name": "Gemini 3 Pro",
                    "architecture": {"input_modalities": ["text", "image"]},
                    "supported_parameters": ["structured_outputs"],
                },
                {
                    "id": "meta/llama-text",
                    "name": "Text only",
                    "architecture": {"input_modalities": ["text"]},
                    "supported_parameters": ["structured_outputs"],
                },
            ]
        }
        calls: list[tuple[str, str | None]] = []

        def fetch(url: str, key: str | None) -> Any:
            calls.append((url, key))
            return listing if url.endswith("/models") else {"data": {}}

        outcome = openrouter_checker(fetch)({"api_key": "sk-or-test"})
        self.assertEqual(
            json.loads(outcome.managed["models"].value),
            [{"id": "api:openrouter/google/gemini-3-pro", "label": "Gemini 3 Pro (OpenRouter)"}],
        )
        self.assertEqual(calls[0], ("https://openrouter.ai/api/v1/key", "sk-or-test"))

        def refuse(url: str, key: str | None) -> Any:
            raise HTTPError(url, 401, "Unauthorized", {}, None)  # type: ignore[arg-type]

        with self.assertRaises(SecretRefused) as raised:
            openrouter_checker(refuse)({"api_key": "bad"})
        self.assertEqual(str(raised.exception), "OpenRouter refused this API key")

    def test_compatible_needs_an_http_address_and_lists_models_for_testing(self) -> None:
        client = SimpleNamespace(
            models=SimpleNamespace(list=lambda: [SimpleNamespace(id="llava:7b")])
        )
        check = compatible_checker(lambda base, key, timeout: client)
        outcome = check({"base_url": "http://localhost:11434/v1", "api_key": ""})
        self.assertIn("test one", outcome.message)
        self.assertNotIn("probed", outcome.managed)
        for bad in ("file:///etc/passwd", "localhost:11434", "http://host/v1?x=1"):
            with self.assertRaises(SecretRefused):
                check({"base_url": bad, "api_key": ""})


if __name__ == "__main__":
    unittest.main()

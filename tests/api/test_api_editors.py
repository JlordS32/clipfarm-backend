import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from credentials.test_secret_store import MemorySource
from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.credentials import CheckOutcome, ManagedValue
from clip_factory.features.editorial import ApiUsageLedger, EditorialFailure

TOKEN = "api-editor-owner-token-" + "x" * 32
COMPATIBLE_MODEL = "api:compatible/llava"
OPENAI_MODEL = "api:openai/gpt-5.5"


def checker(models: list[str]):
    def build(*_: object):
        def check(values: dict[str, str]) -> CheckOutcome:
            listing = [{"id": model, "label": model} for model in models]
            return CheckOutcome("ok", {"models": ManagedValue(json.dumps(listing))})

        return check

    return build


class FakeAgent:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.executions = [{"usage": {"input_tokens": 50, "output_tokens": 10}}]

    def select(self, packet: object, directory: str) -> object:
        if self.fail:
            raise EditorialFailure("The endpoint rejected the editorial request", ambiguous=False)
        return SimpleNamespace(disposition="keep")


@requires_postgres
class ApiEditorRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("api_editors")
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        settings = ServiceSettings(
            database_url=self.isolated.dsn,
            api_token=TOKEN,
            artifact_root=root / "a",
            work_root=root / "w",
        )
        source = MemorySource()
        with (
            patch("clip_factory.features.credentials.store.configured_source", lambda: source),
            patch("clip_factory.app.api.openai_checker", checker([OPENAI_MODEL])),
            patch("clip_factory.app.api.compatible_checker", checker([COMPATIBLE_MODEL])),
        ):
            self.client = TestClient(
                create_app(settings, self.isolated.db), raise_server_exceptions=False
            )
        self.headers = {"Authorization": f"Bearer {TOKEN}"}

    def tearDown(self) -> None:
        self.client.close()
        self.temporary.cleanup()
        self.isolated.close()

    def catalogue(self) -> list[str]:
        settings = self.client.get("/v1/settings", headers=self.headers).json()
        return [item["id"] for item in settings["editorial_models"]]

    def test_checked_models_join_the_catalogue_and_compatible_ones_only_after_a_test(self) -> None:
        self.client.post(
            "/v1/secrets/openai",
            json={"values": {"api_key": "sk-test-0123456789abcdef"}},
            headers=self.headers,
        )
        saved = self.client.post(
            "/v1/secrets/compatible",
            json={"values": {"base_url": "http://localhost:11434/v1"}},
            headers=self.headers,
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["fields"][0]["value"], "http://localhost:11434/v1")
        self.assertEqual(saved.json()["fields"][1]["configured"], True)
        self.assertEqual(saved.json()["fields"][1]["empty"], True)
        self.assertIn(OPENAI_MODEL, self.catalogue())
        self.assertNotIn(COMPATIBLE_MODEL, self.catalogue())
        refused = self.client.post(
            "/v1/settings", json={"default_model": COMPATIBLE_MODEL}, headers=self.headers
        )
        self.assertEqual(refused.status_code, 409)

        with patch("clip_factory.app.api_probe.create_agent", return_value=FakeAgent(fail=True)):
            failed = self.client.post(
                "/v1/editorial/probe", json={"model": COMPATIBLE_MODEL}, headers=self.headers
            )
        self.assertEqual(failed.json()["ok"], False)
        self.assertNotIn(COMPATIBLE_MODEL, self.catalogue())
        with patch("clip_factory.app.api_probe.create_agent", return_value=FakeAgent(fail=False)):
            passed = self.client.post(
                "/v1/editorial/probe", json={"model": COMPATIBLE_MODEL}, headers=self.headers
            )
        self.assertEqual(passed.json()["ok"], True)
        self.assertIn(COMPATIBLE_MODEL, self.catalogue())
        self.assertEqual(
            self.client.post(
                "/v1/settings", json={"default_model": COMPATIBLE_MODEL}, headers=self.headers
            ).status_code,
            200,
        )
        unknown = self.client.post(
            "/v1/editorial/probe", json={"model": "api:openai/not-listed"}, headers=self.headers
        )
        self.assertEqual(unknown.status_code, 404)

    def test_usage_limits_and_the_guard(self) -> None:
        ledger = ApiUsageLedger(self.isolated.db)
        ledger.record("openai-api", {"input_tokens": 900, "output_tokens": 100, "cost_usd": None})
        ledger.record("openrouter-api", {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01})
        ledger.record("openrouter-api", {"input_tokens": 10, "output_tokens": 5, "cost_usd": 0.02})
        limited = self.client.post(
            "/v1/editorial/api-usage/openai/limit",
            json={"monthly_tokens": 1000},
            headers=self.headers,
        )
        rows = {row["group"]: row for row in limited.json()["providers"]}
        self.assertEqual(
            (rows["openai"]["calls"], rows["openai"]["monthly_token_limit"]), (1, 1000)
        )
        self.assertAlmostEqual(rows["openrouter"]["cost_usd"], 0.03)
        with self.assertRaises(EditorialFailure) as raised:
            ledger.guard("openai-api")
        self.assertEqual(raised.exception.state, "waiting_quota")
        ledger.guard("openrouter-api")
        self.client.post(
            "/v1/editorial/api-usage/openai/limit",
            json={"monthly_tokens": None},
            headers=self.headers,
        )
        ledger.guard("openai-api")
        self.assertEqual(
            self.client.post(
                "/v1/editorial/api-usage/aws/limit",
                json={"monthly_tokens": 5},
                headers=self.headers,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/v1/editorial/api-usage/openai/limit",
                json={"monthly_tokens": 0},
                headers=self.headers,
            ).status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()

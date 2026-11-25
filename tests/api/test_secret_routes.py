import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from credentials.test_secret_store import CLIENT_ID, CLIENT_SECRET, MemorySource
from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.credentials import CheckOutcome, ManagedValue, SecretRefused

TOKEN = "secret-routes-owner-token-" + "x" * 32
APP_TOKEN = "managed-app-token-" + "y" * 20


def checker() -> object:
    def check(values: dict[str, str]) -> CheckOutcome:
        if values["client_secret"] == "wrong-secret-value":
            raise SecretRefused("Twitch refused this client ID and secret")
        return CheckOutcome(
            "Twitch accepted these credentials", {"app_token": ManagedValue(APP_TOKEN)}
        )

    return check


@requires_postgres
class SecretRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("secret_routes")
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
            patch("clip_factory.app.api.twitch_checker", checker),
            patch("clip_factory.features.credentials.store.configured_source", lambda: source),
        ):
            self.client = TestClient(
                create_app(settings, self.isolated.db), raise_server_exceptions=False
            )
        self.headers = {"Authorization": f"Bearer {TOKEN}"}

    def tearDown(self) -> None:
        self.client.close()
        self.temporary.cleanup()
        self.isolated.close()

    def test_secrets_are_write_only_and_need_the_owner_token(self) -> None:
        body = {"values": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}}
        self.assertEqual(self.client.post("/v1/secrets/twitch", json=body).status_code, 401)
        saved = self.client.post("/v1/secrets/twitch", json=body, headers=self.headers)
        self.assertEqual(saved.status_code, 200)
        listed = self.client.get("/v1/secrets", headers=self.headers)
        for response in (saved, listed, self.client.get("/v1/settings", headers=self.headers)):
            self.assertNotIn(CLIENT_SECRET, response.text)
            self.assertNotIn(APP_TOKEN, response.text)
        self.assertEqual(listed.json()["key_state"], "ready")
        twitch = listed.json()["groups"][0]
        self.assertTrue(twitch["configured"])
        self.assertEqual(twitch["managed"][0]["name"], "app_token")
        settings = self.client.get("/v1/settings", headers=self.headers).json()
        self.assertTrue(settings["environment"]["twitch_credentials_configured"])

    def test_a_refused_check_is_a_conflict_with_a_reason_and_stores_nothing(self) -> None:
        response = self.client.post(
            "/v1/secrets/twitch",
            json={"values": {"client_id": CLIENT_ID, "client_secret": "wrong-secret-value"}},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"], "Twitch refused this client ID and secret.")
        self.assertNotIn("wrong-secret-value", response.text)
        groups = self.client.get("/v1/secrets", headers=self.headers).json()["groups"]
        self.assertFalse(groups[0]["configured"])

    def test_unknown_groups_and_fields_are_refused(self) -> None:
        self.assertEqual(
            self.client.post(
                "/v1/secrets/aws", json={"values": {"key": "x"}}, headers=self.headers
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                "/v1/secrets/twitch", json={"values": {}, "extra": 1}, headers=self.headers
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.delete("/v1/secrets/twitch", headers=self.headers).status_code, 404
        )


    def test_deleting_returns_the_empty_group(self) -> None:
        body = {"values": {"client_id": CLIENT_ID, "client_secret": CLIENT_SECRET}}
        self.client.post("/v1/secrets/twitch", json=body, headers=self.headers)
        removed = self.client.delete("/v1/secrets/twitch", headers=self.headers)
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(removed.json()["configured"])
        self.assertEqual(removed.json()["managed"], [])


if __name__ == "__main__":
    unittest.main()

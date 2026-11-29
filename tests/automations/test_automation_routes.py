import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from credentials.test_secret_store import MemorySource
from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.streamers import Streamers, WatchConfig

TOKEN = "automation-owner-token-" + "x" * 32


@requires_postgres
class AutomationRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("automation_routes")
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        settings = ServiceSettings(
            database_url=self.isolated.dsn,
            api_token=TOKEN,
            artifact_root=root / "a",
            work_root=root / "w",
        )
        source = MemorySource()
        with patch("clip_factory.features.credentials.store.configured_source", lambda: source):
            self.client = TestClient(
                create_app(settings, self.isolated.db), raise_server_exceptions=False
            )
        self.headers = {"Authorization": f"Bearer {TOKEN}"}
        watch = Streamers(self.isolated.db).upsert_watch(
            WatchConfig(provider="twitch", channel_id="streamer", creator="Streamer", model="m")
        )
        self.profile_id = watch["profile_id"]

    def tearDown(self) -> None:
        self.client.close()
        self.temporary.cleanup()
        self.isolated.close()

    def test_rules_and_profiles_round_trip_through_the_api(self) -> None:
        rule = {
            "name": "Evenings",
            "profile_id": self.profile_id,
            "conditions": {"start_hour": 18, "end_hour": 2, "timezone": "Australia/Sydney"},
            "actions": {"clip_mode": "deterministic", "clips_per_hour": 3},
        }
        created = self.client.post("/v1/automations/rules", json=rule, headers=self.headers)
        self.assertEqual(created.status_code, 201)
        body = created.json()
        self.assertEqual((body["version"], body["actions"]["review"]), (1, "owner"))
        changed = self.client.post(
            f"/v1/automations/rules/{body['id']}",
            json={**rule, "enabled": False},
            headers=self.headers,
        )
        self.assertEqual((changed.json()["version"], changed.json()["enabled"]), (2, False))
        for invalid in (
            {**rule, "conditions": {"start_hour": 18}},
            {**rule, "actions": {"clip_mode": "anything"}},
            {**rule, "script": "rm -rf"},
        ):
            with self.subTest(invalid=invalid):
                response = self.client.post(
                    "/v1/automations/rules", json=invalid, headers=self.headers
                )
                self.assertEqual(response.status_code, 422)
        missing = self.client.post(
            "/v1/automations/rules", json={**rule, "profile_id": "nobody"}, headers=self.headers
        )
        self.assertEqual(missing.status_code, 404)
        turned_on = self.client.post(
            f"/v1/automations/profiles/{self.profile_id}",
            json={"enabled": True},
            headers=self.headers,
        )
        self.assertEqual(turned_on.json()["profiles"], {self.profile_id: True})
        self.assertEqual(len(turned_on.json()["rules"]), 1)
        deleted = self.client.delete(f"/v1/automations/rules/{body['id']}", headers=self.headers)
        self.assertEqual((deleted.status_code, deleted.json()["rules"]), (200, []))
        again = self.client.delete(f"/v1/automations/rules/{body['id']}", headers=self.headers)
        self.assertEqual(again.status_code, 404)
        self.assertEqual(self.client.get("/v1/automations").status_code, 401)

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.operational import effective_settings
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.settings import SettingsPatch, SettingsStore

TEST_TOKEN = "settings-owner-token-" + "x" * 32


@requires_postgres
class SettingsStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("settings_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute("TRUNCATE app_settings")
        self.base = ServiceSettings(database_url=self.isolated.dsn, manual_max_clips=20)
        self.store = SettingsStore(self.db)

    def test_env_defaults_apply_until_a_value_is_saved(self) -> None:
        self.assertEqual(self.store.effective(self.base.operational()), self.base.operational())

        saved = self.store.update(self.base.operational(), SettingsPatch(manual_max_clips=35))

        self.assertEqual(saved.manual_max_clips, 35)
        self.assertEqual(saved.editorial_enabled, self.base.editorial_enabled)
        # Unsaved keys keep following .env while saved keys win.
        changed_env = ServiceSettings(
            database_url=self.isolated.dsn, manual_max_clips=5, max_running_scans=3
        )
        current = self.store.effective(changed_env.operational())
        self.assertEqual((current.manual_max_clips, current.max_running_scans), (35, 3))

    def test_effective_settings_feed_worker_and_scanner_configuration(self) -> None:
        self.store.update(
            self.base.operational(),
            SettingsPatch(editorial_enabled=True, max_running_render=2, max_running_scans=2),
        )

        current = effective_settings(self.db, self.base)

        self.assertTrue(current.editorial_enabled)
        self.assertEqual(current.queue_policy().max_running_render, 2)
        self.assertEqual(current.max_running_scans, 2)
        self.assertEqual(current.database_url, self.base.database_url)

    def test_updates_are_audited(self) -> None:
        self.store.update(self.base.operational(), SettingsPatch(default_model="gpt-5.6-terra"))
        with self.db.connection() as connection:
            event = connection.execute(
                "SELECT data FROM events WHERE kind='settings_updated' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert event is not None
        self.assertEqual(event["data"], {"changed": ["default_model"]})


@requires_postgres
class SettingsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("settings_api_test")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.settings = ServiceSettings(
            database_url=self.isolated.dsn,
            api_token=TEST_TOKEN,
            artifact_root=root / "artifacts",
            work_root=root / "work",
        )
        self.client = TestClient(create_app(self.settings, self.isolated.db))
        self.client.__enter__()
        self.headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self.isolated.close()

    def test_settings_round_trip_without_exposing_secrets(self) -> None:
        initial = self.client.get("/v1/settings", headers=self.headers)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.json()["operational"]["manual_max_clips"], 20)
        environment = initial.json()["environment"]
        self.assertTrue(environment["api_token_configured"])
        self.assertNotIn(TEST_TOKEN, initial.text)
        self.assertNotIn(str(self.settings.artifact_root), initial.text)

        updated = self.client.post(
            "/v1/settings",
            json={"editorial_enabled": True, "manual_max_clips": 40},
            headers=self.headers,
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["operational"]["manual_max_clips"], 40)
        agent = self.client.get("/v1/agent/status", headers=self.headers).json()
        self.assertTrue(agent["editorial_enabled"])

    def test_scan_cap_follows_saved_setting_and_invalid_values_are_rejected(self) -> None:
        self.client.post("/v1/settings", json={"manual_max_clips": 7}, headers=self.headers)
        scan = self.client.post(
            "/v1/scans",
            json={"url": "https://youtu.be/iatsOnNoLiI", "model": "gpt-test"},
            headers={**self.headers, "Idempotency-Key": "settings-scan"},
        )
        self.assertEqual(scan.json()["max_candidates"], 7)

        for body in ({"manual_max_clips": 0}, {"max_running_scans": 99}, {"unknown": 1}):
            with self.subTest(body=body):
                response = self.client.post("/v1/settings", json=body, headers=self.headers)
                self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()

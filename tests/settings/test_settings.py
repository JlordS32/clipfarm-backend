import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.operational import effective_settings
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.editorial import CLAUDE_MODELS, CLAUDE_RUNTIME, CredentialMode
from clip_factory.features.editorial.accounts import ProviderAccount, ProviderStatus
from clip_factory.features.editorial.routes import USAGE_READERS
from clip_factory.features.scans import recording_clip_layout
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
            SettingsPatch(
                editorial_enabled=True,
                max_running_render=2,
                max_running_scans=2,
                default_clip_layout="stack",
            ),
        )

        current = effective_settings(self.db, self.base)

        self.assertTrue(current.editorial_enabled)
        self.assertEqual(current.queue_policy().max_running_render, 2)
        self.assertEqual(current.max_running_scans, 2)
        self.assertEqual(current.default_clip_layout, "stack")
        self.assertEqual(current.database_url, self.base.database_url)

    def test_editorial_runtime_round_trips_and_rejects_an_unknown_runtime(self) -> None:
        self.assertEqual(
            self.store.effective(self.base.operational()).editorial_runtime,
            self.base.editorial_runtime,
        )
        saved = self.store.update(
            self.base.operational(), SettingsPatch(editorial_runtime="codex-tool-free-v1")
        )
        self.assertEqual(saved.editorial_runtime, "codex-tool-free-v1")
        with self.assertRaises(ValueError):
            ServiceSettings(database_url=self.isolated.dsn, editorial_runtime="unknown-runtime-v9")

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
        self.assertEqual(initial.json()["operational"]["default_clip_layout"], "auto")
        environment = initial.json()["environment"]
        self.assertTrue(environment["api_token_configured"])
        self.assertNotIn(TEST_TOKEN, initial.text)
        self.assertNotIn(str(self.settings.artifact_root), initial.text)

        updated = self.client.post(
            "/v1/settings",
            json={"editorial_enabled": True, "manual_max_clips": 40, "default_clip_layout": "fill"},
            headers=self.headers,
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["operational"]["manual_max_clips"], 40)
        self.assertEqual(updated.json()["operational"]["default_clip_layout"], "fill")
        agent = self.client.get("/v1/agent/status", headers=self.headers).json()
        self.assertTrue(agent["editorial_enabled"])
        self.assertEqual(agent["default_provider"], "codex")
        self.assertEqual(
            next(account["id"] for account in agent["providers"] if account["provider"] == "codex"),
            agent["id"],
        )

    def test_model_choice_sets_the_default_and_routes_imports_independently(self) -> None:
        path = "/v1/settings"
        models = self.client.get(path, headers=self.headers).json()["editorial_models"]
        self.assertEqual({option["id"]: option["label"] for option in models}, CLAUDE_MODELS)
        mismatched = self.client.post(
            path, json={"editorial_runtime": CLAUDE_RUNTIME}, headers=self.headers
        )
        self.assertEqual(mismatched.status_code, 409)
        claude_model = "claude-sonnet-5-5"
        updated = self.client.post(path, json={"default_model": claude_model}, headers=self.headers)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["operational"]["editorial_runtime"], CLAUDE_RUNTIME)
        agent = self.client.get("/v1/agent/status", headers=self.headers).json()
        self.assertEqual(agent["default_provider"], "claude")

        for model, provider, runtime in (
            (claude_model, "claude", CLAUDE_RUNTIME),
            (self.settings.default_model, "codex", self.settings.editorial_runtime),
        ):
            with self.subTest(model=model):
                response = self.client.post(
                    "/v1/imports",
                    json={"url": "https://youtu.be/iatsOnNoLiI", "model": model},
                    headers={**self.headers, "Idempotency-Key": f"import-{provider}"},
                )
                self.assertEqual(response.status_code, 202, response.text)
                result = response.json()
                self.assertEqual(result["editorial_provider"], provider)
                with self.isolated.db.connection() as connection:
                    run = connection.execute(
                        "SELECT snapshot FROM runs WHERE id=%s", (result["id"],)
                    ).fetchone()
                assert run is not None
                self.assertEqual(run["snapshot"]["editorial_runtime"], runtime)
                self.assertEqual(run["snapshot"]["model"], model)

        rejected = self.client.post(
            path, json={"default_model": "claude-unknown"}, headers=self.headers
        )
        self.assertEqual(rejected.status_code, 409)

    def test_claude_usage_reads_only_the_selected_profile(self) -> None:
        path = "/v1/editorial/providers/claude"
        with (
            patch.object(ProviderAccount, "status", autospec=True) as status,
            patch.dict(USAGE_READERS) as readers,
        ):

            def signed_in(account: ProviderAccount, mode: CredentialMode) -> ProviderStatus:
                return ProviderStatus(
                    account.provider,
                    mode,
                    account.pinned_version,
                    account.pinned_version,
                    True,
                    True,
                    "pro",
                    datetime.now(UTC),
                )

            status.side_effect = signed_in
            with patch("clip_factory.features.editorial.routes.read_claude_usage") as reader:
                reader.return_value = []
                readers["claude"] = reader
                self.assertEqual(
                    self.client.get(f"{path}/usage?credential_mode=dedicated").status_code, 401
                )
                switched = self.client.post(
                    f"{path}/profile",
                    json={"credential_mode": "dedicated"},
                    headers=self.headers,
                )
                self.assertEqual(switched.status_code, 200)
                stale = self.client.get(
                    f"{path}/usage?credential_mode=shared", headers=self.headers
                )
                self.assertEqual(stale.status_code, 409)
                reader.assert_not_called()
                usage = self.client.get(
                    f"{path}/usage?credential_mode=dedicated", headers=self.headers
                )
                self.assertEqual(usage.json(), {"credential_mode": "dedicated", "windows": []})
                reader.assert_called_once_with("dedicated")

    def test_unknown_editorial_runtime_is_rejected_before_saving(self) -> None:
        response = self.client.post(
            "/v1/settings",
            json={"editorial_runtime": "unknown-runtime-v9"},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 409)
        state = self.client.get("/v1/settings", headers=self.headers).json()
        self.assertEqual(state["operational"]["editorial_runtime"], self.settings.editorial_runtime)

    def test_editorial_provider_status_is_owner_only_and_lists_registered_runtimes(self) -> None:
        path = "/v1/editorial/providers"
        self.assertEqual(self.client.get(path).status_code, 401)

        def fixture_status(account: ProviderAccount, mode: CredentialMode | None) -> ProviderStatus:
            return ProviderStatus(
                account.provider,
                mode or "dedicated",
                account.pinned_version,
                account.pinned_version,
                True,
                False,
                None,
                datetime.now(UTC),
            )

        with patch.object(ProviderAccount, "status", fixture_status):
            response = self.client.get(path, headers=self.headers)
            self.assertEqual(response.status_code, 200)
            providers = {entry["provider"]: entry for entry in response.json()["providers"]}
            self.assertEqual(providers["codex"]["runtimes"], [self.settings.editorial_runtime])
            self.assertEqual(providers["codex"]["admission"]["provider"], "codex")
            self.assertEqual(providers["claude"]["runtimes"], [CLAUDE_RUNTIME])
            self.assertEqual(providers["claude"]["admission"]["provider"], "claude")
            self.assertEqual(providers["claude"]["credential_mode"], "dedicated")
            self.assertNotIn(str(self.settings.work_root), response.text)
            self.assertEqual(
                self.client.post(f"{path}/claude/check", headers=self.headers).status_code, 200
            )
            self.assertEqual(
                self.client.post(f"{path}/unknown/check", headers=self.headers).status_code, 404
            )
            switched = self.client.post(
                f"{path}/codex/profile",
                json={"credential_mode": "shared"},
                headers=self.headers,
            )
            self.assertEqual(switched.status_code, 200)
            self.assertEqual(switched.json()["credential_mode"], "shared")
            latest = self.client.get(path, headers=self.headers).json()["providers"]
            self.assertEqual(latest[0]["credential_mode"], "shared")
            self.assertEqual(latest[1]["credential_mode"], "dedicated")
            usage_path = f"{path}/codex/usage"
            self.assertEqual(
                self.client.get(
                    f"{usage_path}?credential_mode=dedicated", headers=self.headers
                ).status_code,
                409,
            )
            self.assertEqual(
                self.client.get(
                    f"{usage_path}?credential_mode=shared", headers=self.headers
                ).json(),
                {"credential_mode": "shared", "windows": None},
            )
            self.assertEqual(
                self.client.post(
                    f"{path}/codex/profile",
                    json={"credential_mode": "dedicated", "path": "ignored"},
                    headers=self.headers,
                ).status_code,
                422,
            )

        with self.isolated.db.connection() as connection:
            event = connection.execute(
                "SELECT data FROM events WHERE kind='editorial_provider_checked'"
            ).fetchone()
        self.assertEqual(event, {"data": {"provider": "claude"}})

    def test_scan_cap_follows_saved_setting_and_invalid_values_are_rejected(self) -> None:
        self.client.post("/v1/settings", json={"manual_max_clips": 7}, headers=self.headers)
        scan = self.client.post(
            "/v1/scans",
            json={"url": "https://youtu.be/iatsOnNoLiI", "model": "gpt-test"},
            headers={**self.headers, "Idempotency-Key": "settings-scan"},
        )
        self.assertEqual(scan.json()["max_candidates"], 7)

        for body in (
            {"manual_max_clips": 0},
            {"max_running_scans": 99},
            {"default_clip_layout": "wide"},
            {"unknown": 1},
        ):
            with self.subTest(body=body):
                response = self.client.post("/v1/settings", json=body, headers=self.headers)
                self.assertEqual(response.status_code, 422)

    def test_recording_layout_can_override_or_inherit_the_workspace_default(self) -> None:
        scan = self.client.post(
            "/v1/scans",
            json={"url": "https://youtu.be/iatsOnNoLiI", "model": "gpt-test"},
            headers={**self.headers, "Idempotency-Key": "layout-scan"},
        )
        scan_id = scan.json()["id"]
        path = f"/v1/scans/{scan_id}"
        self.assertIsNone(scan.json()["clip_layout"])
        for layout in ("stack", "auto", None):
            with self.subTest(layout=layout):
                saved = self.client.post(
                    f"{path}/layout", json={"layout": layout}, headers=self.headers
                )
                self.assertEqual(saved.status_code, 200)
                self.assertEqual(saved.json()["clip_layout"], layout)
                self.assertEqual(
                    self.client.get(path, headers=self.headers).json()["clip_layout"], layout
                )
                with self.isolated.db.connection() as connection:
                    self.assertEqual(recording_clip_layout(connection, scan_id), layout)
        self.assertEqual(
            self.client.post(
                f"{path}/layout", json={"layout": "wide"}, headers=self.headers
            ).status_code,
            422,
        )


if __name__ == "__main__":
    unittest.main()

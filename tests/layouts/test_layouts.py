import unittest
from typing import Any

from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.layouts import (
    LayoutCreate,
    LayoutStore,
    custom_layout_spec,
    ensure_layout_preference,
)

TEST_TOKEN = "layouts-owner-token-" + "x" * 32
PNG_SIGNATURE = bytes([0x89]) + b"PNG"
MISSING = "custom:00000000-0000-4000-8000-000000000000"


def layout_body(name: str = "Cam top") -> dict[str, Any]:
    return {
        "name": name,
        "spec": {
            "background": {"kind": "blur"},
            "panels": [
                {"source": "webcam", "frame": {"x": 0, "y": 0, "width": 1080, "height": 640}},
                {"source": "gameplay", "frame": {"x": 0, "y": 640, "width": 1080, "height": 1280}},
            ],
            "captions": {"centre_y": 1500},
        },
    }


@requires_postgres
class LayoutStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("layout_test")
        cls.db = cls.isolated.db

    @classmethod
    def tearDownClass(cls) -> None:
        cls.isolated.close()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "TRUNCATE clip_layouts,recording_scans,app_settings,events RESTART IDENTITY CASCADE"
            )
        settings = ServiceSettings(database_url=self.isolated.dsn, api_token=TEST_TOKEN)
        self.client = TestClient(create_app(settings, database=self.db))
        self.client.headers["Authorization"] = f"Bearer {TEST_TOKEN}"

    def test_layouts_are_created_listed_renamed_and_validated(self) -> None:
        created = self.client.post("/v1/layouts", json=layout_body()).json()
        self.assertEqual(created["name"], "Cam top")
        self.assertEqual(
            [item["id"] for item in self.client.get("/v1/layouts").json()], [created["id"]]
        )
        renamed = self.client.post(
            f"/v1/layouts/{created['id']}", json={"name": "  Cam   first "}
        ).json()
        self.assertEqual(renamed["name"], "Cam first")
        broken = layout_body()
        broken["spec"]["panels"][0]["frame"]["x"] = 1
        self.assertEqual(self.client.post("/v1/layouts", json=broken).status_code, 422)
        self.assertEqual(self.client.get("/v1/layouts/unknown").status_code, 404)

    def test_preview_renders_a_still_on_a_test_card(self) -> None:
        response = self.client.post("/v1/layouts/preview", json={"spec": layout_body()["spec"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertTrue(response.content.startswith(PNG_SIGNATURE))
        frame = self.client.get("/v1/layouts/frame")
        self.assertEqual((frame.status_code, frame.headers["content-type"]), (200, "image/png"))
        self.assertTrue(frame.content.startswith(PNG_SIGNATURE))
        self.assertEqual(self.client.get("/v1/layouts/frame?scan_id=nope").status_code, 404)
        missing = self.client.post(
            "/v1/layouts/preview", json={"spec": layout_body()["spec"], "scan_id": "nope"}
        )
        self.assertEqual(missing.status_code, 404)

    def test_preferences_name_existing_layouts_only_and_deleting_resets_them(self) -> None:
        layout = LayoutStore(self.db).create(LayoutCreate.model_validate(layout_body()))
        preference = f"custom:{layout['id']}"
        with self.db.connection() as connection:
            ensure_layout_preference(connection, preference)
            ensure_layout_preference(connection, "stack")
            with self.assertRaises(LookupError):
                ensure_layout_preference(connection, MISSING)
            self.assertIsNotNone(custom_layout_spec(connection, preference))
            connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,detector,max_candidates,clip_layout) "
                "VALUES('scan-1','key-1','https://www.youtube.com/watch?v=iatsOnNoLiI','m','{}',5,%s)",
                (preference,),
            )
        self.assertEqual(
            self.client.post("/v1/settings", json={"default_clip_layout": preference}).status_code,
            200,
        )
        self.assertEqual(
            self.client.post("/v1/settings", json={"default_clip_layout": MISSING}).status_code, 404
        )

        self.assertEqual(
            self.client.delete(f"/v1/layouts/{layout['id']}").json(),
            {"id": layout["id"], "deleted": True},
        )
        with self.db.connection() as connection:
            scan = connection.execute(
                "SELECT clip_layout FROM recording_scans WHERE id='scan-1'"
            ).fetchone()
            self.assertIsNone(custom_layout_spec(connection, preference))
        assert scan is not None
        self.assertIsNone(scan["clip_layout"])
        self.assertEqual(
            self.client.get("/v1/settings").json()["operational"]["default_clip_layout"], "auto"
        )
        self.assertEqual(self.client.get("/v1/layouts").json(), [])


if __name__ == "__main__":
    unittest.main()

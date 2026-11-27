import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from clip_factory.features.layouts.routes import register_layout_routes
from clip_factory.features.processing import FontLibrary
from clip_factory.infrastructure.concurrency import ConcurrencyLimitReached


class PreviewBusyTests(unittest.TestCase):
    def test_previews_over_the_cap_are_told_to_retry(self) -> None:
        app = FastAPI()
        register_layout_routes(
            app, Mock(), lambda value: value, lambda _: (None, None), FontLibrary()
        )
        with (
            patch(
                "clip_factory.features.layouts.routes.ConcurrencyLimit.slot",
                side_effect=ConcurrencyLimitReached("full"),
            ),
            TestClient(app) as client,
        ):
            response = client.get("/v1/layouts/frame")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "2")


if __name__ == "__main__":
    unittest.main()

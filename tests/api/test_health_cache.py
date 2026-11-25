import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from tests.support.postgres import IsolatedSchema, requires_postgres


@requires_postgres
class HealthCheckTests(unittest.TestCase):
    def test_a_burst_of_readiness_checks_reaches_the_database_once(self) -> None:
        isolated = IsolatedSchema("health")
        try:
            root = Path(tempfile.mkdtemp())
            settings = ServiceSettings(
                database_url=isolated.dsn,
                api_token="t" * 40,
                artifact_root=root / "artifacts",
                work_root=root / "work",
            )
            with (
                patch.object(isolated.db, "ready", return_value=True) as ready,
                TestClient(create_app(settings, isolated.db)) as client,
            ):
                for _ in range(5):
                    self.assertEqual(client.get("/health/ready").status_code, 200)
            self.assertEqual(ready.call_count, 1)
        finally:
            isolated.close()


if __name__ == "__main__":
    unittest.main()

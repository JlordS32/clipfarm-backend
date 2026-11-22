import unittest
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from clip_factory.features.quality import register_quality_routes
from tests.support.postgres import IsolatedSchema, requires_postgres


@requires_postgres
class QualityTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("quality")
        self.addCleanup(schema.close)
        self.db = schema.db
        app = FastAPI()
        register_quality_routes(app, self.db)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_empty_cohort_has_null_rates(self) -> None:
        payload = self.client.get("/v1/quality").json()
        self.assertEqual(payload["recordings"], 0)
        self.assertIsNone(payload["pick_rate"])
        self.assertIsNone(payload["approval_rate"])
        self.assertIsNone(payload["clips_per_recording"])

    def test_scan_quality_counts_distinct_clips_and_latest_revision_decisions(self) -> None:
        with self.db.connection() as connection:
            scans = [
                (str(uuid4()), state) for state in ("ready", "partial", "no_candidates", "scanning")
            ]
            for scan_id, state in scans:
                connection.execute(
                    "INSERT INTO recording_scans (id,idempotency_key,url,model,state,coverage,detector,max_candidates) "
                    "VALUES (%s,%s,'https://www.youtube.com/watch?v=ABCDEFGHIJK','fixture',%s,%s,'{}',10)",
                    (scan_id, scan_id, state, Jsonb([[0, 12000]])),
                )
            connection.execute("INSERT INTO streams (stream_key) VALUES ('quality')")
            connection.execute(
                "INSERT INTO artifacts (id,size_bytes,kind) VALUES (%s,1,'video')", ("a" * 64,)
            )
            for run_id in ("approved", "rejected", "revised"):
                connection.execute(
                    "INSERT INTO runs (id,idempotency_key,source_id,source_metadata,snapshot,stream_key,state) "
                    "VALUES (%s,%s,%s,'{}','{}','quality','succeeded')",
                    (run_id, run_id, run_id),
                )
                initial = connection.execute(
                    "INSERT INTO clip_revisions (run_id,revision,artifact_id,decision,technical) "
                    "VALUES (%s,0,%s,'{}','{}') RETURNING id",
                    (run_id, "a" * 64),
                ).fetchone()
                assert initial is not None
                connection.execute(
                    "INSERT INTO reviews (run_id,revision_id,action) VALUES (%s,%s,%s)",
                    (run_id, initial["id"], "reject" if run_id == "rejected" else "approve"),
                )
                if run_id == "revised":
                    connection.execute(
                        "INSERT INTO clip_revisions (run_id,revision,artifact_id,decision,technical) "
                        "VALUES (%s,1,%s,'{}','{}')",
                        (run_id, "a" * 64),
                    )
            candidates = [
                (scans[0][0], "approved", True),
                (scans[0][0], "revised", True),
                (scans[0][0], None, True),
                (scans[1][0], "approved", True),
                (scans[1][0], "rejected", True),
                (scans[1][0], None, False),
                (scans[3][0], None, False),
            ]
            for scan_id, run_id, picked in candidates:
                connection.execute(
                    "INSERT INTO scan_candidates (scan_id,start_ms,end_ms,anchor_ms,strength,evidence,"
                    "preview_url,run_id,picked_at) VALUES (%s,0,1000,500,1,'{}','https://example.com',"
                    "%s,CASE WHEN %s THEN now() END)",
                    (scan_id, run_id, picked),
                )
        response = self.client.get("/v1/quality")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "scope": "recording_scans",
                "recordings": 3,
                "candidates": 6,
                "picked_candidates": 5,
                "clips": 3,
                "reviewed_clips": 2,
                "approved_clips": 1,
                "pick_rate": 5 / 6,
                "approval_rate": 0.5,
                "clips_per_recording": 1.0,
            },
        )

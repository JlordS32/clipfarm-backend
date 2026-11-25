import io
import shutil
import tempfile
import unittest
from pathlib import Path

from clip_factory.features.events import ChangeFeed, record_event
from clip_factory.features.imports import SourceCredit, SourceRegistrar
from clip_factory.features.jobs import JobQueue
from clip_factory.features.quality.figures import quality_figures
from clip_factory.features.scans.store import ScanStore
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.features.storage.deletion import OwnerDeletion
from tests.support.postgres import IsolatedSchema, requires_postgres

URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"


@requires_postgres
class EdgeCaseFixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("edge_cases")
        self.db = self.isolated.db
        self.root = Path(tempfile.mkdtemp())
        self.store = FilesystemArtifactStore(self.root / "artifacts", 1 << 30)

    def tearDown(self) -> None:
        self.isolated.close()
        shutil.rmtree(self.root, ignore_errors=True)

    def scan(self, scan_id: str, created_at: str = "2026-11-20T00:00:00Z") -> None:
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,state,detector,max_candidates,"
                "created_at) VALUES(%s,%s,%s,'fixture','ready','{}',10,%s)",
                (scan_id, scan_id, URL, created_at),
            )

    def candidate(
        self, scan_id: str, start_ms: int, state: str = "available", run_id: str | None = None
    ) -> int:
        with self.db.connection() as connection:
            row = connection.execute(
                "INSERT INTO scan_candidates(scan_id,start_ms,end_ms,anchor_ms,strength,evidence,"
                'preview_url,state,run_id,picked_at) VALUES(%s,%s,%s,%s,9,\'{"summary":"Loud"}\',%s,'
                "%s,%s,CASE WHEN %s<>'available' THEN now() END) RETURNING id",
                (
                    scan_id,
                    start_ms,
                    start_ms + 30_000,
                    start_ms + 10_000,
                    URL,
                    state,
                    run_id,
                    state,
                ),
            ).fetchone()
        assert row is not None
        return int(row["id"])

    def fixture_run(self, key: str) -> str:
        run = SourceRegistrar(JobQueue(self.db), self.store, self.root / "work").submit_stream(
            io.BytesIO(key.encode()), SourceCredit("Fixture", URL), "gpt-5", key
        )
        return str(run["id"])

    def test_retired_picks_leave_the_quality_figures(self) -> None:
        self.scan("recording")
        self.candidate("recording", 0, state="retired")
        self.candidate("recording", 60_000)
        figures = quality_figures(self.db)
        self.assertEqual((figures.candidates, figures.picked_candidates), (1, 0))

    def test_cleanup_keeps_only_the_newest_changes(self) -> None:
        with self.db.connection() as connection:
            for _ in range(5):
                record_event(connection, None, "settings_updated")
        feed = ChangeFeed(self.db)
        tail = feed.tail()
        self.assertEqual(feed.prune(keep=2, apply=False), 3)
        self.assertEqual(feed.prune(keep=2, apply=True), 3)
        self.assertEqual([change.cursor for change in feed.after(0)], [tail - 1, tail])

    def test_deleting_a_job_offers_its_moment_again(self) -> None:
        self.scan("recording")
        run_id = self.fixture_run("picked")
        picked = self.candidate("recording", 90_000, state="queued", run_id=run_id)
        with self.db.connection() as connection:
            connection.execute("UPDATE runs SET state='failed' WHERE id=%s", (run_id,))
            connection.execute("UPDATE jobs SET status='failed' WHERE run_id=%s", (run_id,))

        OwnerDeletion(self.db, self.store).delete_run(run_id)

        recording = ScanStore(self.db).get("recording")
        assert recording is not None
        [offered] = recording["candidates"]
        self.assertNotEqual(offered["id"], picked)
        self.assertEqual(
            (offered["start_ms"], offered["state"], offered["run_id"]), (90_000, "available", None)
        )
        with self.db.connection() as connection:
            old = connection.execute(
                "SELECT state,run_id FROM scan_candidates WHERE id=%s", (picked,)
            ).fetchone()
        self.assertEqual(old, {"state": "retired", "run_id": run_id})

    def test_scan_list_pages_through_recordings_that_share_a_timestamp(self) -> None:
        for scan_id in ("a", "b", "c"):
            self.scan(scan_id)
        store = ScanStore(self.db)
        seen: list[str] = []
        page = store.list_scans(limit=1)
        while page:
            seen.append(page[0]["id"])
            last = page[0]
            page = store.list_scans(
                limit=1, before=last["created_at"].isoformat(), before_id=last["id"]
            )
        self.assertEqual(seen, ["c", "b", "a"])


if __name__ == "__main__":
    unittest.main()

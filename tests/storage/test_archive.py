import unittest

from psycopg.types.json import Jsonb
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.features.clips import ClipReviews
from clip_factory.features.clips.listing import ClipGalleryFilters
from clip_factory.features.storage.archive import ClipArchive


@requires_postgres
class ClipArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("archive_test")
        self.db = self.isolated.db
        self.archive = ClipArchive(self.db)
        self.reviews = ClipReviews(self.db)
        for run_id, disposition in (
            ("kept", "approve"),
            ("dropped", "reject"),
            ("other", "reject"),
        ):
            self.make_clip(run_id, disposition)

    def tearDown(self) -> None:
        self.isolated.close()

    def make_clip(self, run_id: str, disposition: str) -> None:
        with self.db.connection() as connection:
            connection.execute("INSERT INTO streams(stream_key) VALUES('s') ON CONFLICT DO NOTHING")
            connection.execute(
                "INSERT INTO artifacts(id,size_bytes,kind) VALUES(%s,10,'video') ON CONFLICT DO NOTHING",
                ("a" * 64,),
            )
            connection.execute(
                "INSERT INTO runs(id,idempotency_key,source_id,source_metadata,snapshot,stream_key,state,"
                "disposition) VALUES(%s,%s,%s,'{}','{}','s','succeeded',%s)",
                (run_id, run_id, run_id, disposition),
            )
            row = connection.execute(
                "INSERT INTO clip_revisions(run_id,revision,artifact_id,decision,technical) "
                "VALUES(%s,1,%s,%s,'{}') RETURNING id",
                (run_id, "a" * 64, Jsonb({"title": run_id})),
            ).fetchone()
            assert row is not None
            connection.execute(
                "UPDATE runs SET current_revision_id=%s,approved_revision_id=%s WHERE id=%s",
                (row["id"], row["id"] if disposition == "approve" else None, run_id),
            )

    def gallery(self) -> list[str]:
        return sorted(row["run_id"] for row in self.reviews.list_gallery(ClipGalleryFilters()))

    def test_archived_clips_leave_every_list_and_come_back_on_restore(self) -> None:
        self.assertEqual(self.archive.archive(["kept", "missing"]), ["kept"])
        self.assertEqual(self.gallery(), ["dropped", "other"])
        self.assertEqual([row["run_id"] for row in self.archive.clips()], ["kept"])
        # Still openable, so the owner can look before restoring.
        clip = self.reviews.get_clip("kept")
        assert clip is not None
        self.assertIsNotNone(clip["archived_at"])
        self.assertEqual(self.archive.restore(["kept"]), ["kept"])
        self.assertEqual(self.gallery(), ["dropped", "kept", "other"])

    def test_all_rejected_clips_are_archived_together(self) -> None:
        self.assertEqual(sorted(self.archive.archive_rejected()), ["dropped", "other"])
        self.assertEqual(self.gallery(), ["kept"])
        self.assertEqual(self.archive.archive_rejected(), [])


if __name__ == "__main__":
    unittest.main()

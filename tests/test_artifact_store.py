import tempfile
import unittest
from pathlib import Path

from clip_factory.features.storage import FilesystemArtifactStore

STORE_LIMIT_BYTES = 10


class FilesystemArtifactStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.directory = Path(self._directory.name)
        self.store = FilesystemArtifactStore(self.directory / "store", STORE_LIMIT_BYTES)

    def tearDown(self) -> None:
        self._directory.cleanup()

    def _source(self, content: bytes) -> Path:
        source = self.directory / "source"
        source.write_bytes(content)
        return source

    def test_duplicate_content_reuses_artifact_without_consuming_budget(self) -> None:
        first = self.store.put_file(self._source(b"abcdef"))
        second = self.store.put_file(self._source(b"ghij"))

        self.assertEqual(self.store.put_file(self._source(b"abcdef")), first)
        self.assertEqual(self.store.put_file(self._source(b"ghij")), second)
        self.assertEqual((self.store.root / ".usage").read_text(encoding="ascii"), "10")

    def test_growth_beyond_budget_is_rejected_and_leaves_no_partial_artifact(self) -> None:
        existing = self.store.put_file(self._source(b"abcdefgh"))

        with self.assertRaises(ValueError):
            self.store.put_file(self._source(b"xyz"))
        artifacts = [
            path.name for path in self.store.root.iterdir() if not path.name.startswith(".")
        ]
        self.assertEqual(artifacts, [existing])

    def test_counter_recovers_after_external_delete_and_invalidation(self) -> None:
        removable = self.store.put_file(self._source(b"abcdefgh"))
        self.store.path_for(removable).unlink()

        # A stale counter stays conservative until invalidated.
        with self.assertRaises(ValueError):
            self.store.put_file(self._source(b"xyz"))

        with self.store.lock():
            self.store.invalidate_usage()
        self.store.put_file(self._source(b"xyz"))
        self.assertEqual((self.store.root / ".usage").read_text(encoding="ascii"), "3")

    def test_corrupt_counter_is_recomputed_from_artifacts(self) -> None:
        self.store.put_file(self._source(b"abcdefgh"))
        (self.store.root / ".usage").write_text("garbage", encoding="ascii")

        with self.assertRaises(ValueError):
            self.store.put_file(self._source(b"xyz"))
        self.store.put_file(self._source(b"xy"))
        self.assertEqual((self.store.root / ".usage").read_text(encoding="ascii"), "10")


if __name__ == "__main__":
    unittest.main()

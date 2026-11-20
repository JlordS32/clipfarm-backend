import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clip_factory.features.imports import SourceCredit, import_source
from clip_factory.features.storage import FilesystemArtifactStore


class SourceImportTests(unittest.TestCase):
    def test_repeat_import_preserves_credit_and_reuses_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "fixture.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=size=64x64:rate=10",
                    "-t",
                    "1",
                    "-c:v",
                    "libx264",
                    str(video),
                ],
                check=True,
                timeout=30,
            )
            store = FilesystemArtifactStore(root / "store")
            credit = SourceCredit("fixture", "https://example.com/source")
            first = import_source(video, credit, store)
            self.assertEqual(first, import_source(video, credit, store))
            manifest = json.loads(store.path_for(first).read_text())
            self.assertIsNone(manifest["credit"]["broadcast_offset_ms"])
            self.assertEqual(manifest["media"]["duration_ms"], 1000)
            other = import_source(video, SourceCredit("other", credit.original_url), store)
            self.assertNotEqual(first, other)
            self.assertEqual(len(list(store.root.iterdir())), 3)

    def test_failed_copy_does_not_publish_or_leave_scratch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input"
            source.write_bytes(b"fixture")
            store = FilesystemArtifactStore(root / "store")
            with (
                patch("clip_factory.features.storage.artifacts.os.replace", side_effect=OSError),
                self.assertRaises(OSError),
            ):
                store.put_file(source)
            self.assertEqual(list(store.root.iterdir()), [])

    def test_artifact_ids_cannot_traverse_storage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            store = FilesystemArtifactStore(Path(directory))
            with self.assertRaises(ValueError):
                store.path_for("../secret")


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from clip_factory.features.providers import chat_replay
from clip_factory.features.providers.chat_replay import fetch_chat_replay
from clip_factory.features.providers.contracts import ProviderError

URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"


class FakeDownload:
    """Stands in for yt-dlp: each poll appends one chunk of replay, then the process exits."""

    def __init__(self, destination: Path, chunks: list[bytes], returncode: int = 0) -> None:
        self.file = destination / "chat.live_chat.json"
        self.chunks = list(chunks)
        self.final = returncode
        self.returncode: int | None = None
        self.killed = False

    def poll(self) -> int | None:
        if self.chunks:
            with self.file.open("ab") as replay:
                replay.write(self.chunks.pop(0))
            return None
        self.returncode = self.final if self.returncode is None else self.returncode
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.chunks.clear()
        self.returncode = -9

    def wait(self, timeout: float) -> int | None:
        return self.returncode


def offset_line(offset_ms: int) -> bytes:
    return b'{"replayChatItemAction": {"videoOffsetTimeMsec": "%d"}}\n' % offset_ms


class ChatReplayDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.destination = Path(folder.name) / "replay"
        self.commands: list[list[str]] = []
        for name, value in (("REPLAY_POLL_SECONDS", 0), ("REPLAY_PROGRESS_SECONDS", 0)):
            patcher = patch.object(chat_replay, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_with(self, download: Any, **limits: int) -> Any:
        def launch(command: list[str], **_: object) -> Any:
            self.commands.append(command)
            return download(self.destination)

        progress: list[int] = []
        with patch.object(chat_replay.subprocess, "Popen", side_effect=launch):
            replay = fetch_chat_replay(
                URL,
                self.destination,
                byte_limit=limits.get("byte_limit", 1 << 20),
                timeout_seconds=limits.get("timeout_seconds", 60),
                progress=progress.append,
            )
        return replay, progress

    def test_a_finished_download_is_complete_and_reports_progress(self) -> None:
        replay, progress = self.run_with(
            lambda folder: FakeDownload(folder, [offset_line(5_000), offset_line(65_000)])
        )
        self.assertTrue(replay.complete)
        self.assertEqual(progress[-1], 65_000)
        command = self.commands[0]
        self.assertIn("--no-cookies-from-browser", command)
        self.assertEqual(command[-2:], ["--", URL])

    def test_the_byte_limit_stops_the_download_and_keeps_what_arrived(self) -> None:
        downloads: list[FakeDownload] = []

        def large(folder: Path) -> FakeDownload:
            downloads.append(FakeDownload(folder, [b"x" * 600, b"x" * 600, b"x" * 600]))
            return downloads[-1]

        replay, _ = self.run_with(large, byte_limit=1_000)
        self.assertFalse(replay.complete)
        self.assertTrue(downloads[0].killed)

    def test_the_time_limit_stops_a_slow_download(self) -> None:
        replay, _ = self.run_with(
            lambda folder: FakeDownload(folder, [offset_line(1_000)] * 50), timeout_seconds=0
        )
        self.assertFalse(replay.complete)

    def test_a_failed_download_with_partial_chat_is_partial(self) -> None:
        replay, _ = self.run_with(
            lambda folder: FakeDownload(folder, [offset_line(1)], returncode=1)
        )
        self.assertFalse(replay.complete)

    def test_temporary_fragment_files_are_not_read_as_the_replay(self) -> None:
        self.destination.mkdir(parents=True)
        replay = self.destination / "chat.live_chat.json.part"
        replay.write_bytes(offset_line(5_000))
        (self.destination / "chat.live_chat.json.part-Frag12.part").write_bytes(b"x")
        self.assertEqual(chat_replay._replay_files(self.destination), [replay])

    def test_no_replay_and_no_downloader_are_provider_errors(self) -> None:
        with self.assertRaisesRegex(ProviderError, "chat_replay_unavailable"):
            self.run_with(lambda folder: FakeDownload(folder, [], returncode=1))
        with (
            patch.object(chat_replay.subprocess, "Popen", side_effect=OSError("missing")),
            self.assertRaisesRegex(ProviderError, "resolver_unavailable"),
        ):
            fetch_chat_replay(URL, self.destination, 1, 1)


if __name__ == "__main__":
    unittest.main()

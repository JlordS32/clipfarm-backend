import json
import subprocess
import tempfile
import threading
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from clip_factory.features.processing import WhisperTranscriber


class TranscriptionCacheTests(unittest.TestCase):
    def test_concurrent_cache_misses_use_isolated_scratch_and_publish_valid_json(self) -> None:
        rendezvous = threading.Barrier(2)
        outputs: list[Path] = []

        def decode(command: list[str], **kwargs: object) -> None:
            path = Path(command[-1])
            outputs.append(path)
            with wave.open(str(path), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(16000)
                audio.writeframes(b"\x00\x00" * 160)
            rendezvous.wait(timeout=10)

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "source"
            source.write_bytes(b"identical source")
            cache = directory / "cache"
            agents = [WhisperTranscriber(), WhisperTranscriber()]
            for agent in agents:
                agent._model = Mock()
                agent._model.transcribe.return_value = (
                    [SimpleNamespace(words=[SimpleNamespace(word="hello", start=0, end=0.1)])],
                    None,
                )
            with (
                patch(
                    "clip_factory.features.processing.evidence.subprocess.run", side_effect=decode
                ),
                ThreadPoolExecutor(max_workers=2) as pool,
            ):
                futures = [pool.submit(agent.transcribe, source, cache) for agent in agents]
                results = [future.result(timeout=15) for future in futures]
            self.assertEqual(results[0], results[1])
            self.assertEqual(len(set(outputs)), 2)
            published = list(cache.glob("*.json"))
            self.assertEqual(len(published), 1)
            self.assertFalse(any(path.is_dir() for path in cache.iterdir()))
            self.assertEqual(json.loads(published[0].read_text())["words"][0]["text"], "hello")
            with patch("clip_factory.features.processing.evidence.subprocess.run") as run:
                self.assertEqual(agents[0].transcribe(source, cache), results[0])
                run.assert_not_called()

    def test_decode_failure_removes_attempt_scratch_without_publishing(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            source = directory / "source"
            source.write_bytes(b"source")
            agent = WhisperTranscriber()
            agent._model = Mock()
            with (
                patch(
                    "clip_factory.features.processing.evidence.subprocess.run",
                    side_effect=subprocess.TimeoutExpired("ffmpeg", 120),
                ),
                self.assertRaises(subprocess.TimeoutExpired),
            ):
                agent.transcribe(source, directory / "cache")
            self.assertEqual(list((directory / "cache").glob("*.json")), [])
            self.assertFalse(any(path.is_dir() for path in (directory / "cache").iterdir()))

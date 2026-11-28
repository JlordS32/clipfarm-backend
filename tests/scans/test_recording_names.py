import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from clip_factory.app import recording_names
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.editorial import EditorialFailure, RecordingName
from clip_factory.features.providers import stream_title

SCAN = {
    "id": "scan-1",
    "state": "ready",
    "name": "IM BACK!! 24hr GTA RP - day 3 !discord !merch",
    "name_origin": "stream",
    "model": "gpt-5.6-sol",
    "creator": "Behzinga",
    "duration_ms": 9_000_000,
    "candidates": [
        {
            "start_ms": 1000 * index,
            "end_ms": 1000 * index + 900,
            "strength": index,
            "evidence": {"summary": f"moment {index}"},
        }
        for index in range(20)
    ],
}


class StreamTitleTests(unittest.TestCase):
    def test_a_stream_title_becomes_one_bounded_line(self) -> None:
        self.assertEqual(stream_title("  GTA  RP\n with the boys "), "GTA RP with the boys")
        self.assertEqual(len(stream_title("x" * 500) or ""), 120)
        self.assertIsNone(stream_title("   "))
        self.assertIsNone(stream_title(None))


class RecordingNameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.settings = ServiceSettings(
            database_url="postgresql://unused", api_token="x" * 32, work_root=Path("unused-work")
        )
        self.current = MagicMock(editorial_enabled=True, editorial_naming=True)
        self.store = MagicMock()
        self.store.get.return_value = dict(SCAN)
        self.queue = MagicMock()
        self.queue.account_status.return_value = {
            "state": "ready",
            "active_invocations": 0,
            "credential_mode": None,
        }
        self.agent = MagicMock()
        self.agent.name_recording.return_value = RecordingName(
            name='"GTA RP day 3: the heist goes wrong"'
        )

    def run_naming(self, **overrides: Any) -> None:
        for name, value in overrides.items():
            setattr(self, name, value)
        with (
            patch.object(recording_names, "effective_settings", return_value=self.current),
            patch.object(
                recording_names,
                "default_editor",
                return_value=("gpt-5.6-sol", "codex-tool-free-v1", "codex"),
            ),
            patch.object(recording_names, "ScanStore", return_value=self.store),
            patch.object(recording_names, "JobQueue", return_value=self.queue),
            patch.object(recording_names, "SecretStore"),
            patch.object(recording_names, "create_agent", return_value=self.agent) as create,
        ):
            recording_names.name_finished_recording(MagicMock(), self.settings, "scan-1")
        self.create = create

    def test_a_finished_recording_gets_the_editors_name_without_quotes(self) -> None:
        self.run_naming()
        packet = self.agent.name_recording.call_args.args[0]
        self.assertEqual(packet.source_credit["title"], SCAN["name"])
        self.assertEqual(len(packet.candidates), recording_names.NAMING_MOMENTS)
        self.assertEqual(packet.candidates[0]["summary"], "moment 19")
        self.assertEqual(packet.frames, [])
        self.assertEqual(self.create.call_args.kwargs["max_calls"], 1)
        self.store.name_by_editor.assert_called_once_with(
            "scan-1", "GTA RP day 3: the heist goes wrong"
        )

    def test_nothing_is_called_when_naming_is_off_or_the_owner_named_it(self) -> None:
        self.current.editorial_naming = False
        self.run_naming()
        self.current.editorial_naming = True
        self.store.get.return_value = {**SCAN, "name_origin": "owner"}
        self.run_naming()
        self.store.get.return_value = {**SCAN, "state": "scanning"}
        self.run_naming()
        # Scanned with no AI editor: not even the name goes to one.
        self.store.get.return_value = {**SCAN, "model": "as-picked"}
        self.run_naming()
        self.agent.name_recording.assert_not_called()

    def test_a_busy_or_paused_editor_is_not_asked(self) -> None:
        self.queue.account_status.return_value = {"state": "ready", "active_invocations": 1}
        self.run_naming()
        self.queue.account_status.return_value = {"state": "waiting_quota", "active_invocations": 0}
        self.run_naming()
        self.agent.name_recording.assert_not_called()

    def test_a_spent_plan_pauses_the_editor_and_keeps_the_stream_title(self) -> None:
        self.agent.name_recording.side_effect = EditorialFailure(
            "limit", state="waiting_quota", ambiguous=False
        )
        self.run_naming()
        self.queue.set_account_state.assert_called_once_with(
            "waiting_quota", "waiting_quota", provider="codex"
        )
        self.store.name_by_editor.assert_not_called()

    def test_an_unclear_failure_changes_nothing(self) -> None:
        self.agent.name_recording.side_effect = EditorialFailure("lost", ambiguous=True)
        self.run_naming()
        self.queue.set_account_state.assert_not_called()
        self.store.name_by_editor.assert_not_called()


if __name__ == "__main__":
    unittest.main()

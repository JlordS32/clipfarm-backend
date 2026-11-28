import json
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from clip_factory.features.editorial import (
    ClaudeAgent,
    EditorialBudgetExhausted,
    EditorialFailure,
    EvidencePacket,
)
from clip_factory.features.editorial.accounts import EDITORIAL_ACCOUNTS, ProviderStatus
from clip_factory.features.editorial.providers.claude import agent, usage

MODEL = "claude-sonnet-5-5"
DECISION = {
    "packet_id": "fixture",
    "disposition": "keep",
    "reason": "Evidence has a payoff",
    "start_ms": 0,
    "end_ms": 1000,
    "title": "A worthwhile moment",
    "caption": "",
    "layout": "blur",
    "evidence_ids": ["frame-one"],
    "concerns": [],
}


def write_events(path: Path, *events: dict[str, object]) -> None:
    path.write_text("\n".join(json.dumps(event) for event in events), encoding="utf-8")


class ClaudeAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        frame = self.root / ("a" * 64)
        frame.write_bytes(b"\xff\xd8\xfffixture image")
        self.packet = EvidencePacket(
            packet_id="fixture",
            duration_ms=1000,
            source_credit={},
            transcript=[],
            candidates=[],
            frames=[{"id": "frame-one", "timestamp_ms": 0, "file": str(frame)}],
        )
        self.account = EDITORIAL_ACCOUNTS["claude"]

    def _status(self, signed_in: bool) -> ProviderStatus:
        version = self.account.pinned_version
        return ProviderStatus(
            "claude",
            "dedicated",
            version,
            version,
            True,
            signed_in,
            "pro",
            datetime.now(UTC),
        )

    def test_select_and_assess_use_the_structured_result_and_image_input(self) -> None:
        execution = ClaudeAgent(MODEL, max_calls=2, credential_mode="dedicated")
        assessment = {
            "packet_id": "fixture",
            "outcome": "accept",
            "reason": "Preview established",
            "replacement": None,
        }
        expected = iter((DECISION, assessment))

        def cli_fixture(
            command: list[str], prompt: str, _: Path, events: Path, *args: object, **kwargs: object
        ) -> None:
            self.assertEqual(command[command.index("--model") + 1], MODEL)
            self.assertIn("--disable-slash-commands", command)
            self.assertIn("--json-schema", command)
            payload = json.loads(prompt)
            self.assertTrue(payload["client_composed"])
            text, image = payload["message"]["content"]
            self.assertIn("frame-one", text["text"])
            self.assertNotIn(str(self.root), text["text"])
            self.assertEqual(image["source"]["media_type"], "image/jpeg")
            self.assertEqual(image["source"]["data"], "/9j/Zml4dHVyZSBpbWFnZQ==")
            write_events(
                events,
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "structured_output": next(expected),
                    "usage": {"input_tokens": 42, "output_tokens": 20},
                },
            )

        with (
            patch.object(type(self.account), "status", return_value=self._status(True)) as status,
            patch.object(
                agent, "print_command", side_effect=lambda _mode: (["claude", "--tools", ""], {})
            ),
            patch.object(agent, "run_editorial", side_effect=cli_fixture),
        ):
            decision = execution.select(self.packet, str(self.root))
            self.assertEqual(decision.model_dump(), {**DECISION, "tags": [], "hashtags": []})
            self.assertEqual(
                execution.assess(self.packet, decision, str(self.root)).model_dump(), assessment
            )
            with self.assertRaises(EditorialBudgetExhausted):
                execution.select(self.packet, str(self.root))
            self.assertEqual(status.call_count, 2)
            status.assert_called_with("dedicated")

        self.assertEqual(
            execution.executions[0]["usage"], {"input_tokens": 42, "output_tokens": 20}
        )
        self.assertEqual(execution.executions[1]["call"], 2)

    def test_signed_out_agent_does_not_start_a_model_process(self) -> None:
        with (
            patch.object(type(self.account), "status", return_value=self._status(False)),
            patch.object(agent, "run_editorial") as run,
        ):
            with self.assertRaises(EditorialFailure) as caught:
                ClaudeAgent(MODEL).select(self.packet, str(self.root))
            self.assertEqual(caught.exception.state, "auth_required")
            self.assertFalse(caught.exception.ambiguous)
            run.assert_not_called()

    def test_unexpected_tools_and_quota_rejections_do_not_produce_edits(self) -> None:
        events = self.root / "events.jsonl"
        quota = {"type": "result", "subtype": "success", "is_error": True, "api_error_status": 429}
        write_events(
            events,
            {
                "type": "assistant",
                "message": {"content": [{"type": "tool_use", "name": "Bash", "id": "x"}]},
            },
            quota,
        )
        with self.assertRaisesRegex(ValueError, "unexpected tool use"):
            agent._result(events, {})
        self.assertIsNone(agent._reported_failure(events))

        write_events(events, quota)
        self.assertEqual(agent._reported_failure(events), "waiting_quota")
        with self.assertRaises(EditorialFailure) as caught:
            agent._result(events, {})
        self.assertEqual(caught.exception.state, "waiting_quota")

    def test_usage_reads_model_scopes_only_from_the_cli_local_command(self) -> None:
        def fixture(command: list[str], prompt: str, _: Path, events: Path, *args: object) -> None:
            message = json.loads(prompt)
            self.assertNotIn("client_composed", message)
            self.assertEqual(message["message"]["content"], "/usage")
            write_events(
                events,
                {
                    "type": "assistant",
                    "usage_report": {
                        "rate_limits": {
                            "limits": [
                                {
                                    "kind": "session",
                                    "percent": 12.5,
                                    "resets_at": "2026-11-24T12:00:00Z",
                                },
                                {
                                    "kind": "weekly_scoped",
                                    "group": "weekly",
                                    "percent": 92,
                                    "scope": {"model": {"display_name": "Sonnet"}},
                                    "resets_at": None,
                                },
                                {"kind": "weekly_all", "percent": -1},
                            ]
                        }
                    },
                },
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "local_command": "usage",
                },
            )

        with (
            patch.object(usage, "print_command", return_value=(["claude"], {})) as command,
            patch.object(usage, "run_editorial", side_effect=fixture),
        ):
            windows = usage.read_usage("dedicated")
            command.assert_called_once_with("dedicated")
        assert windows is not None
        self.assertEqual(
            [window["label"] for window in windows], ["Current session", "Weekly limit · Sonnet"]
        )
        self.assertEqual(windows[0]["used_percent"], 12.5)
        self.assertEqual(windows[0]["resets_at"], datetime(2026, 11, 24, 12, tzinfo=UTC))

        events = self.root / "usage.jsonl"
        write_events(events, {"type": "result", "subtype": "success", "is_error": False})
        self.assertIsNone(usage._windows(events))

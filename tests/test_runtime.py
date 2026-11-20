import json
import tempfile
import unittest
from pathlib import Path

from clip_factory.features.editorial.runtime import execution_usage


class ExecutionEventTests(unittest.TestCase):
    def test_tool_activity_is_rejected_instead_of_becoming_a_valid_decision(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "events.jsonl"
            path.write_text(
                json.dumps({"type": "item.completed", "item": {"type": "command_execution"}})
            )
            with self.assertRaises(RuntimeError):
                execution_usage(path)

    def test_usage_is_read_from_events_not_the_final_message(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "events.jsonl"
            path.write_text(
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"type": "agent_message", "text": "not usage"},
                    }
                )
                + "\n"
                + json.dumps(
                    {"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20}}
                )
            )
            self.assertEqual(execution_usage(path), {"input_tokens": 100, "output_tokens": 20})

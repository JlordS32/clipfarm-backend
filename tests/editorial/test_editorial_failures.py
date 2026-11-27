import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clip_factory.app.worker import entry as stage_entry
from clip_factory.features.editorial import (
    CodexAgent,
    EditorialBudgetExhausted,
    EditorialDisabled,
    EditorialFailure,
    EvidencePacket,
)
from clip_factory.features.editorial.runtime import (
    reported_reset,
    run_editorial,
    subscription_environment,
)
from clip_factory.features.jobs import (
    InvocationBudgetExhausted,
    InvocationSlotOccupied,
    ModelAccountUnavailable,
)


class EditorialTransportTests(unittest.TestCase):
    def execute(self, program: str) -> EditorialFailure:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with self.assertRaises(EditorialFailure) as raised:
                run_editorial(
                    [sys.executable, "-c", program],
                    "",
                    directory,
                    directory / "events.jsonl",
                    10,
                    subscription_environment(),
                )
            return raised.exception

    def test_unknown_post_launch_exit_is_ambiguous(self) -> None:
        failure = self.execute("import sys; sys.exit(1)")
        self.assertEqual(failure.state, "blocked")
        self.assertTrue(failure.ambiguous)

    def test_transport_disconnect_is_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with (
                patch("clip_factory.features.editorial.runtime.subprocess.Popen") as launch,
                patch("clip_factory.features.editorial.runtime.subprocess.run"),
                self.assertRaises(EditorialFailure) as raised,
            ):
                launch.return_value.communicate.side_effect = [OSError("disconnected"), (None, "")]
                run_editorial(
                    ["fixture"],
                    "",
                    directory,
                    directory / "events.jsonl",
                    10,
                    subscription_environment(),
                )
            self.assertEqual(raised.exception.state, "blocked")
            self.assertTrue(raised.exception.ambiguous)
            launch.return_value.kill.assert_called_once()

    def test_only_reported_quota_auth_and_model_errors_are_known(self) -> None:
        for code, state in [
            ("usage_limit_reached", "waiting_quota"),
            ("authentication_error", "auth_required"),
            ("model_not_found", "blocked"),
        ]:
            with self.subTest(code=code):
                event = json.dumps({"type": "turn.failed", "error": {"code": code}})
                failure = self.execute(f"import sys; print({event!r},flush=True); sys.exit(1)")
                self.assertEqual(failure.state, state)
                self.assertFalse(failure.ambiguous)
        event = json.dumps({"type": "item.completed", "item": {"text": "quota_exceeded"}})
        self.assertTrue(self.execute(f"import sys; print({event!r}); sys.exit(1)").ambiguous)

    def test_codex_spent_plan_sentence_is_a_usage_limit_with_its_reset_time(self) -> None:
        # Codex 0.154 reports a spent ChatGPT plan only as a sentence; it used to block the account as ambiguous.
        message = (
            "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), "
            "or try again at Nov 29th, 2026 12:39 PM."
        )
        events = "\n".join(
            json.dumps(event)
            for event in (
                {"type": "error", "message": message},
                {"type": "turn.failed", "error": {"message": message}},
            )
        )
        failure = self.execute(f"import sys; print({events!r},flush=True); sys.exit(1)")
        self.assertEqual(failure.state, "waiting_quota")
        self.assertFalse(failure.ambiguous)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "events-1.jsonl"
            path.write_text(events, encoding="utf-8")
            reset = reported_reset(path)
            path.write_text(
                json.dumps({"type": "error", "message": "try again later"}), encoding="utf-8"
            )
            unnamed = reported_reset(path)
        assert reset is not None
        self.assertEqual(
            (reset.year, reset.month, reset.day, reset.hour, reset.minute), (2026, 11, 29, 12, 39)
        )
        self.assertIsNotNone(reset.tzinfo)
        self.assertIsNone(unnamed)

    def test_failed_process_creation_is_not_a_launched_call(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with self.assertRaises(EditorialFailure) as raised:
                run_editorial(
                    [str(directory / "missing-executable")],
                    "",
                    directory,
                    directory / "events.jsonl",
                    10,
                    subscription_environment(),
                )
            self.assertEqual(raised.exception.state, "blocked")
            self.assertFalse(raised.exception.ambiguous)

    def test_timeout_remains_compatible_and_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                run_editorial(
                    [sys.executable, "-c", "import time; time.sleep(30)"],
                    "",
                    directory,
                    directory / "events.jsonl",
                    1,
                    subscription_environment(),
                )
            self.assertIsInstance(raised.exception, EditorialFailure)
            self.assertTrue(raised.exception.ambiguous)


class EditorialFailurePropagationTests(unittest.TestCase):
    def test_completion_read_and_malformed_event_failures_remain_ambiguous(self) -> None:
        original_read = Path.read_text
        for fault in ("completion_read", "non_dict_event"):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as root:
                directory = Path(root)
                agent = CodexAgent("fixture")
                event_reads = 0

                def read(path: Path, *args: object, fault: str = fault, **kwargs: object) -> str:
                    nonlocal event_reads
                    if path.name == "events-1.jsonl":
                        event_reads += 1
                        if fault == "completion_read" and event_reads == 2:
                            raise OSError("completion record became unavailable")
                    return original_read(path, *args, **kwargs)

                def transport(*args: object, fault: str = fault) -> None:
                    events = args[3]
                    assert isinstance(events, Path)
                    payload = (
                        []
                        if fault == "non_dict_event"
                        else {"type": "turn.completed", "usage": {"input_tokens": 7}}
                    )
                    events.write_text(json.dumps(payload), encoding="utf-8")

                with (
                    patch(
                        "clip_factory.features.editorial.providers.codex.agent.codex_command",
                        return_value=["fixture"],
                    ),
                    patch(
                        "clip_factory.features.editorial.providers.codex.agent.subprocess.run",
                        return_value=subprocess.CompletedProcess(
                            [], 0, "Logged in using ChatGPT", ""
                        ),
                    ),
                    patch(
                        "clip_factory.features.editorial.providers.codex.agent.restricted_catalog",
                        return_value=directory / "models.json",
                    ),
                    patch(
                        "clip_factory.features.editorial.providers.codex.agent.run_editorial",
                        side_effect=transport,
                    ),
                    patch.object(Path, "read_text", new=read),
                    self.assertRaises(EditorialFailure) as raised,
                ):
                    agent.select(self.packet(), root)
                self.assertTrue(raised.exception.ambiguous)
                self.assertEqual(raised.exception.state, "blocked")
                self.assertEqual(agent.calls, 1)
                metadata = json.loads((directory / "execution-1.json").read_text())
                self.assertEqual(metadata["failure"], {"state": "blocked", "ambiguous": True})
                self.assertEqual(agent.executions, [metadata])
                if fault == "completion_read":
                    self.assertEqual(metadata["usage"], {"input_tokens": 7})

    def packet(self) -> EvidencePacket:
        return EvidencePacket(
            packet_id="source",
            duration_ms=1000,
            source_credit={},
            transcript=[],
            frames=[],
            candidates=[],
        )

    def test_preflight_configuration_failure_blocks_without_launch(self) -> None:
        with (
            tempfile.TemporaryDirectory() as root,
            patch(
                "clip_factory.features.editorial.providers.codex.agent.codex_command",
                side_effect=RuntimeError("missing"),
            ),
            patch("clip_factory.features.editorial.providers.codex.agent.run_editorial") as launch,
            self.assertRaises(EditorialFailure) as raised,
        ):
            CodexAgent("fixture").select(self.packet(), root)
        self.assertEqual(raised.exception.state, "blocked")
        self.assertFalse(raised.exception.ambiguous)
        launch.assert_not_called()

    def test_failure_retains_event_metadata_and_is_propagated_to_stage(self) -> None:
        def failed_transport(*args: object) -> None:
            events = args[3]
            assert isinstance(events, Path)
            events.write_text(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 7}}))
            raise EditorialFailure("transport exited", ambiguous=True)

        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            agent = CodexAgent("fixture")
            with (
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.codex_command",
                    return_value=["fixture"],
                ),
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, "Logged in using ChatGPT", ""),
                ),
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.restricted_catalog",
                    return_value=directory / "models.json",
                ),
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.run_editorial",
                    side_effect=failed_transport,
                ),
                self.assertRaises(EditorialFailure),
            ):
                agent.select(self.packet(), root)
            metadata = json.loads((directory / "execution-1.json").read_text())
            self.assertEqual(metadata["usage"], {"input_tokens": 7})
            self.assertEqual(metadata["failure"], {"state": "blocked", "ambiguous": True})
            self.assertEqual(agent.executions, [metadata])

            claim = directory / "claim.json"
            claim.write_text(json.dumps({"stage": "select", "context": {}}))
            with (
                patch.object(sys, "argv", ["stage_entry", str(claim)]),
                patch.object(stage_entry.ServiceSettings, "from_env"),
                patch.object(stage_entry, "Database"),
                patch.object(
                    stage_entry.StageActions,
                    "execute",
                    side_effect=EditorialFailure("unknown", ambiguous=True),
                ),
            ):
                stage_entry.main()
            failure = json.loads((directory / "outcome.json").read_text())["failure"]
            self.assertEqual(failure["state"], "blocked")
            self.assertTrue(failure["error"]["ambiguous"])

    def test_exit_without_terminal_completion_remains_ambiguous(self) -> None:
        def incomplete_transport(*args: object) -> None:
            events = args[3]
            assert isinstance(events, Path)
            events.write_text(json.dumps({"type": "thread.started"}))

        with tempfile.TemporaryDirectory() as root:
            with (
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.codex_command",
                    return_value=["fixture"],
                ),
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, "Logged in using ChatGPT", ""),
                ),
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.restricted_catalog",
                    return_value=Path(root) / "models.json",
                ),
                patch(
                    "clip_factory.features.editorial.providers.codex.agent.run_editorial",
                    side_effect=incomplete_transport,
                ),
                self.assertRaises(EditorialFailure) as raised,
            ):
                CodexAgent("fixture").select(self.packet(), root)
            self.assertTrue(raised.exception.ambiguous)


class StageFailureStateTests(unittest.TestCase):
    def test_typed_errors_map_to_failure_states(self) -> None:
        cases: list[tuple[Exception, str, str]] = [
            (EditorialDisabled("disabled"), "select", "blocked"),
            (EditorialBudgetExhausted("exhausted"), "assess", "blocked"),
            (InvocationBudgetExhausted("exhausted"), "select", "blocked"),
            (ModelAccountUnavailable("blocked"), "select", "blocked"),
            (InvocationSlotOccupied("occupied"), "select", "retry"),
            (
                EditorialFailure("auth", state="auth_required", ambiguous=False),
                "select",
                "auth_required",
            ),
            (ValueError("invalid"), "render", "failed"),
            (ValueError("invalid"), "select", "retry"),
            (RuntimeError("transient"), "prepare", "retry"),
        ]
        with tempfile.TemporaryDirectory() as root:
            for error, stage, state in cases:
                with self.subTest(error=type(error).__name__, stage=stage):
                    self.assertEqual(stage_entry.failure_state(error, stage, Path(root)), state)

    def test_reported_provider_failure_outranks_local_classification(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            events = Path(root) / "events-1.jsonl"
            events.write_text(json.dumps({"type": "error", "message": "usage_limit_reached"}))
            state = stage_entry.failure_state(RuntimeError("transport"), "select", Path(root))
        self.assertEqual(state, "waiting_quota")


if __name__ == "__main__":
    unittest.main()

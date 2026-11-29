import json
import subprocess
import time
from contextlib import suppress
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from clip_factory.features.editorial.contracts import (
    RECORDING_NAME_TASK,
    Decision,
    EvidencePacket,
    PreviewAssessment,
    RecordingName,
)
from clip_factory.features.editorial.credentials import CredentialMode
from clip_factory.features.editorial.instructions import EDITORIAL_INSTRUCTIONS, selection_task
from clip_factory.features.editorial.runtime import (
    EditorialBudgetExhausted,
    EditorialFailure,
    codex_command,
    codex_subscription_active,
    execution_usage,
    run_editorial,
    subscription_environment,
)

from .policy import RUNTIME_POLICY_VERSION, editorial_arguments, restricted_catalog

Response = TypeVar("Response", bound=BaseModel)


class CodexAgent:
    def __init__(
        self,
        model: str,
        max_calls: int = 3,
        timeout_seconds: int = 180,
        *,
        credential_mode: CredentialMode | None = None,
    ) -> None:
        self.model = model
        self.max_calls = max_calls
        self.timeout_seconds = timeout_seconds
        self.credential_mode = credential_mode
        self.calls = 0
        self.executions: list[dict[str, object]] = []

    def select(
        self, packet: EvidencePacket, directory: str, *, owner_note: str | None = None
    ) -> Decision:
        return self._invoke(packet, selection_task(owner_note), Decision, Path(directory))

    def assess(
        self, packet: EvidencePacket, decision: Decision, directory: str
    ) -> PreviewAssessment:
        return self._invoke(
            packet,
            "Assess preview of edit: " + decision.model_dump_json(),
            PreviewAssessment,
            Path(directory),
        )

    def name_recording(self, packet: EvidencePacket, directory: str) -> RecordingName:
        return self._invoke(packet, RECORDING_NAME_TASK, RecordingName, Path(directory))

    def _invoke(
        self, packet: EvidencePacket, task: str, schema: type[Response], directory: Path
    ) -> Response:
        if self.calls >= self.max_calls:
            raise EditorialBudgetExhausted("Editorial invocation budget exhausted")
        try:
            prefix = codex_command(self.credential_mode)
            environment = subscription_environment(self.credential_mode)
            login = subprocess.run(
                prefix + ["login", "status"],
                capture_output=True,
                text=True,
                env=environment,
                timeout=15,
                check=False,
            )
            if not codex_subscription_active(login):
                raise EditorialFailure(
                    "ChatGPT subscription authentication expected",
                    state="auth_required",
                    ambiguous=False,
                )
            directory.mkdir(parents=True, exist_ok=True)
            catalog = restricted_catalog(prefix, environment, directory, self.model)
            number = self.calls + 1
            schema_path = directory / f"schema-{number}.json"
            final_path = directory / f"final-{number}.json"
            schema_path.write_text(json.dumps(schema.model_json_schema()), encoding="utf-8")
            command = prefix + editorial_arguments(self.model, schema_path, final_path, catalog)
            for frame in packet.frames:
                command.extend(["--image", str(frame["file"])])
            command.append("-")
        except EditorialFailure:
            raise
        except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise EditorialFailure("Editorial preflight failed", ambiguous=False) from error
        self.calls += 1
        prompt = EDITORIAL_INSTRUCTIONS + task + "\nPACKET:\n" + packet.model_dump_json()
        started = time.monotonic()
        events_path = directory / f"events-{number}.jsonl"
        metadata: dict[str, object] = {
            "model": self.model,
            "runtime_policy": RUNTIME_POLICY_VERSION,
            "prompt_version": "editorial-v2",
            "call": number,
            "events_file": events_path.name,
        }
        try:
            run_editorial(
                command,
                prompt,
                directory,
                events_path,
                self.timeout_seconds,
                environment,
            )
            try:
                metadata["usage"] = execution_usage(events_path)
                completed = any(
                    json.loads(line).get("type") == "turn.completed"
                    for line in events_path.read_text(encoding="utf-8").splitlines()
                )
            except (OSError, RuntimeError, ValueError, TypeError, AttributeError) as error:
                raise EditorialFailure(
                    "Editorial execution evidence is invalid", ambiguous=True
                ) from error
            if not completed:
                raise EditorialFailure("Editorial completion was not observed", ambiguous=True)
        except EditorialFailure as error:
            metadata["failure"] = {"state": error.state, "ambiguous": error.ambiguous}
            raise
        finally:
            metadata["elapsed_seconds"] = round(time.monotonic() - started, 3)
            if events_path.is_file() and "usage" not in metadata:
                try:
                    metadata["usage"] = execution_usage(events_path)
                except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
                    pass
            self.executions.append(metadata)
            # Diagnostic publication must not turn an ambiguous transport into a retryable OSError.
            with suppress(OSError):
                (directory / f"execution-{number}.json").write_text(
                    json.dumps(metadata, indent=2), encoding="utf-8"
                )
        return schema.model_validate_json(final_path.read_text(encoding="utf-8"))

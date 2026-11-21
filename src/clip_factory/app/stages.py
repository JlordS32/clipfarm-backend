from dataclasses import asdict
from pathlib import Path
from typing import Any

from clip_factory.features.editorial import CodexAgent, Decision, validate_decision
from clip_factory.features.imports import (
    CaptureSourceContext,
    SourceCredit,
    VideoLinkImport,
    fetch_video_window,
    import_source,
    pipeline_snapshot,
)
from clip_factory.features.jobs import JobQueue
from clip_factory.features.processing import (
    FFmpegRenderer,
    Transcript,
    WhisperTranscriber,
    validate_render,
)
from clip_factory.features.storage import FilesystemArtifactStore

from .components import ComponentConfig, resolve_components, validate_component_config
from .editing import render_preview
from .preparation import prepare_packet
from .settings import ServiceSettings
from .stage_artifacts import StageArtifacts


class StageActions:
    def __init__(
        self, queue: JobQueue, settings: ServiceSettings, claim: dict[str, Any], workspace: Path
    ) -> None:
        self.queue = queue
        self.settings = settings
        self.claim = claim
        self.workspace = workspace
        self.artifacts = StageArtifacts(
            FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes), workspace
        )
        self.context = claim["context"]

    def execute(self) -> dict[str, Any]:
        snapshot = self.claim["snapshot"]
        components = ComponentConfig.from_snapshot(snapshot)
        validate_component_config(components)
        if snapshot != pipeline_snapshot(snapshot["model"], **components.snapshot()):
            raise ValueError("Installed pipeline differs from the submitted configuration snapshot")
        actions = {
            "prepare": self.prepare,
            "select": self.select,
            "render": self.render,
            "assess": self.assess,
        }
        result, next_stage = actions[self.claim["stage"]]()
        return {"result": result, "artifacts": self.artifacts.registered, "next_stage": next_stage}

    def prepare(self) -> tuple[dict[str, Any], str]:
        metadata = self.claim["source_metadata"]
        store = self.artifacts.store
        fetched: dict[str, Any] = {}
        if "video_link" in metadata:
            request = VideoLinkImport.model_validate(
                {**metadata["video_link"], "model": self.claim["snapshot"]["model"]}
            )
            path = self.workspace / "linked-source.mp4"
            try:
                credit = fetch_video_window(request, path, self.settings.upload_limit_bytes)
                media_id = self.artifacts.put(path, "source")
            finally:
                path.unlink(missing_ok=True)
            fetched = {"media_artifact_id": media_id, "credit": asdict(credit)}
        else:
            credit = SourceCredit(**metadata["credit"])
            media_id = metadata["media_artifact_id"]

        capture_context = (
            CaptureSourceContext.model_validate(metadata["capture_context"])
            if "capture_context" in metadata
            else None
        )
        source_id = import_source(
            store.path_for(media_id),
            credit,
            store,
            capture_context=capture_context,
        )
        self.artifacts.registered.append(
            {
                "id": source_id,
                "size_bytes": store.path_for(source_id).stat().st_size,
                "kind": "json",
            }
        )
        transcriber = WhisperTranscriber()
        components = resolve_components(ComponentConfig.from_snapshot(self.claim["snapshot"]))
        packet, source = prepare_packet(
            source_id, store, transcriber, components.detector, components.ranker, self.workspace
        )
        transcript = transcriber.transcribe(source, self.workspace.parent / "transcripts")
        result: dict[str, Any] = {
            "packet_artifact_id": self.artifacts.persist_packet(packet, "packet.json"),
            "transcript_artifact_id": self.artifacts.json(
                transcript.model_dump(), "transcript.json"
            ),
            "prepared_source_id": source_id,
            "candidates": packet.candidates,
        }
        if fetched:
            result["fetched_source"] = fetched
        return result, "select"

    def _agent(self) -> CodexAgent:
        if not self.settings.editorial_enabled:
            raise RuntimeError(
                "editorial_disabled: validate the P0 runtime before enabling unattended calls"
            )
        self.queue.reserve_invocation(
            self.claim["id"], self.claim["lease_token"], str(self.workspace)
        )
        return CodexAgent(self.claim["snapshot"]["model"], max_calls=1)

    def select(self) -> tuple[dict[str, Any], str | None]:
        packet = self.artifacts.packet(self.context["packet_artifact_id"])
        try:
            agent = self._agent()
        except RuntimeError as error:
            if "budget exhausted" not in str(error):
                raise
            return {
                "disposition": "needs_review",
                "editorial_notice": "invocation_budget_exhausted",
            }, None
        decision = agent.select(packet, str(self.workspace))
        validate_decision(decision, packet)
        return {
            "decision": decision.model_dump(),
            "decision_artifact_id": self.artifacts.json(decision.model_dump(), "decision.json"),
            "editorial_execution": agent.executions,
            "disposition": decision.disposition,
        }, "render" if decision.disposition == "keep" else None

    def render(self) -> tuple[dict[str, Any], str]:
        packet = self.artifacts.packet(
            self.context.get("preview_packet_artifact_id", self.context["packet_artifact_id"])
        )
        decision = Decision.model_validate(self.context["decision"])
        validate_decision(decision, packet)
        transcript = Transcript.model_validate(
            self.artifacts.load(self.context["transcript_artifact_id"])
        )
        source = self.artifacts.store.path_for(self.claim["source_metadata"]["media_artifact_id"])
        clip, preview = render_preview(
            source,
            transcript,
            decision,
            packet,
            FFmpegRenderer(),
            self.workspace / f"revision-{self.claim['revision']}",
        )
        technical = validate_render(clip, decision.end_ms - decision.start_ms)
        return {
            "clip_artifact_id": self.artifacts.put(clip, "video"),
            "technical": technical.__dict__,
            "decision": decision.model_dump(),
            "preview_packet_artifact_id": self.artifacts.persist_packet(preview, "preview.json"),
        }, "assess"

    def assess(self) -> tuple[dict[str, Any], str | None]:
        packet = self.artifacts.packet(self.context["preview_packet_artifact_id"])
        decision = Decision.model_validate(self.context["decision"])
        try:
            agent = self._agent()
        except RuntimeError as error:
            if "budget exhausted" not in str(error):
                raise
            return {
                "disposition": "needs_review",
                "assessment": {
                    "packet_id": packet.packet_id,
                    "outcome": "needs_review",
                    "reason": "Invocation budget exhausted; owner review required",
                    "replacement": None,
                },
            }, None
        assessment = agent.assess(packet, decision, str(self.workspace))
        if assessment.packet_id != packet.packet_id:
            raise ValueError("Assessment source mismatch")
        result: dict[str, Any] = {
            "assessment": assessment.model_dump(),
            "editorial_execution": agent.executions,
            "disposition": "ready_for_review"
            if assessment.outcome == "accept"
            else assessment.outcome,
        }
        if assessment.outcome == "revise":
            replacement = assessment.replacement
            if replacement is None:
                raise ValueError("Revision requires a replacement edit")
            validate_decision(replacement, packet)
            if replacement.disposition != "keep":
                raise ValueError("Replacement must be renderable")
            if self.queue.reserve_rerender(self.claim["id"], self.claim["lease_token"]):
                result["decision"] = replacement.model_dump()
                return result, "render"
            result["disposition"] = "needs_review"
        return result, None

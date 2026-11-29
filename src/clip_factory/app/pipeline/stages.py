import logging
from dataclasses import asdict
from pathlib import Path
from typing import Any

from clip_factory.app.components import (
    ComponentConfig,
    create_agent,
    create_renderer,
    provider_for_runtime,
    resolve_components,
    validate_component_config,
)
from clip_factory.app.pipeline.artifacts import StageArtifacts
from clip_factory.app.pipeline.editing import (
    assessment_disposition,
    choose_layout,
    render_clip,
    render_preview,
    validate_assessment,
)
from clip_factory.app.pipeline.preparation import prepare_packet
from clip_factory.app.pipeline.webcam_memory import (
    recording_box,
    remember_recording_box,
    remembered_webcam_boxes,
)
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.credentials import SecretStore
from clip_factory.features.editorial import (
    Decision,
    EditorialAgent,
    EditorialDisabled,
    EvidencePacket,
    as_picked_decision,
    validate_decision,
    with_recording_box,
)
from clip_factory.features.imports import (
    CaptureSourceContext,
    SourceCredit,
    VideoLinkImport,
    fetch_video_window,
    import_source,
    pipeline_snapshot,
)
from clip_factory.features.jobs import (
    ASK_AGAIN,
    MAKE_CLIP,
    PASS_CONTEXT,
    InvocationBudgetExhausted,
    JobQueue,
    clip_duration_limit,
    verdict_history,
)
from clip_factory.features.layouts import custom_layout_spec
from clip_factory.features.processing import (
    FRAMED_LAYOUTS,
    FRAMING_ESTIMATOR_ID,
    CustomLayoutSpec,
    FontLibrary,
    NormalizedRectangle,
    Transcript,
    WebcamBoxFramingEstimator,
    Word,
    validate_render,
)
from clip_factory.features.scans import recording_clip_layout, recording_display_name
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.infrastructure.logging import log_event
from clip_factory.limits import NO_EDITOR_MODEL, SOURCE_WINDOW_MAX_MS

logger = logging.getLogger(__name__)
OWNER_PASS_REASON = "Made over the editor’s pass"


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
        self.components = ComponentConfig.from_snapshot(snapshot)
        validate_component_config(self.components)
        if snapshot != pipeline_snapshot(snapshot["model"], **self.components.snapshot()):
            raise ValueError("Installed pipeline differs from the submitted configuration snapshot")
        actions = {
            "prepare": self.prepare,
            "select": self.select,
            "render": self.render,
            "assess": self.assess,
        }
        result, next_stage = actions[self.claim["stage"]]()
        return {"result": result, "artifacts": self.artifacts.registered, "next_stage": next_stage}

    def prepare(self) -> tuple[dict[str, Any], str | None]:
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
            fetched = {"media_artifact_id": media_id, "credit": credit.provenance()}
            if credit.source_channel is not None:
                fetched["source_channel"] = asdict(credit.source_channel)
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
        components = resolve_components(self.components)
        webcam_box = recording_box(self.queue.db, self.claim["run_id"])
        prepared = prepare_packet(
            source_id,
            store,
            components.transcriber,
            components.detector,
            components.ranker,
            self.workspace,
            framing_estimator=components.framing_estimator,
            # Only the webcam-box estimator uses remembered boxes; older recorded estimators skip the lookup.
            known_webcam_boxes=remembered_webcam_boxes(self.queue.db, store, credit.creator)
            if isinstance(components.framing_estimator, WebcamBoxFramingEstimator)
            else (),
            recording_box=webcam_box,
        )
        # The first webcam box the current estimator finds becomes the recording's box for all its clips.
        framing = prepared.packet.framing
        if (
            webcam_box is None
            and framing is not None
            and framing.webcam_rect is not None
            and framing.producer == FRAMING_ESTIMATOR_ID
        ):
            remember_recording_box(self.queue.db, self.claim["run_id"], framing.webcam_rect)
        result: dict[str, Any] = {
            "packet_artifact_id": self.artifacts.persist_packet(prepared.packet, "packet.json"),
            "transcript_artifact_id": self.artifacts.json(
                prepared.transcript.model_dump(), "transcript.json"
            ),
            "prepared_source_id": source_id,
            "candidates": prepared.packet.candidates,
        }
        if fetched:
            result["fetched_source"] = fetched
        if self._renders_as_picked() and (picked := self._as_picked(prepared.packet)) is not None:
            result.update(picked)
            return result, "render"
        if self._without_editor():
            # Nothing was sampled to cut from, and the owner asked for no editor, so the owner decides.
            result.update(disposition="needs_review", editorial_notice="as_picked_unavailable")
            return result, None
        return result, "select"

    def _without_editor(self) -> bool:
        """The owner chose no AI editor for this clip, so no stage may call one."""
        return bool(self.claim["snapshot"].get("model") == NO_EDITOR_MODEL)

    def _renders_as_picked(self) -> bool:
        """With the AI editor off, or no editor chosen for this clip, a moment the owner chose renders as picked.
        Live capture has no owner pick, so its moments keep waiting for the editor instead of becoming unjudged
        clips."""
        return (
            not self.settings.editorial_enabled or self._without_editor()
        ) and "capture_context" not in self.claim["source_metadata"]

    def _as_picked(
        self, packet: EvidencePacket, *, over_editor_pass: bool = False
    ) -> dict[str, Any] | None:
        metadata = self.claim["source_metadata"]
        origin = metadata.get("origin") if isinstance(metadata.get("origin"), dict) else {}
        window = metadata.get("video_link") if isinstance(metadata.get("video_link"), dict) else {}
        anchor = origin.get("anchor_ms")
        title = None
        if isinstance(origin.get("scan_id"), str):
            with self.queue.db.connection() as connection:
                title = recording_display_name(connection, origin["scan_id"])
        credit = metadata.get("credit") if isinstance(metadata.get("credit"), dict) else {}
        try:
            window_limit = {"max_duration_ms": SOURCE_WINDOW_MAX_MS} if over_editor_pass else {}
            decision = as_picked_decision(
                packet,
                title or str(credit.get("creator") or ""),
                anchor - int(window.get("start_ms") or 0) if isinstance(anchor, int) else None,
                **window_limit,
            )
        except ValueError as error:
            # Nothing sampled to anchor the edit on; the run waits for the editor as it did before.
            log_event(
                logger,
                logging.WARNING,
                "job.as_picked.unavailable",
                job=self.claim.get("id"),
                reason=error,
            )
            return None
        result: dict[str, Any] = {
            "decision": decision.model_dump(),
            "disposition": decision.disposition,
            "editorial_mode": "off",
        }
        verdicts = verdict_history(self.context, result)
        # No editor judged it, so the verdict says how the clip was made rather than claiming a selection.
        verdicts[-1] = {**verdicts[-1], "stage": "as_picked"}
        result["verdicts"] = verdicts
        return result

    def _agent(self) -> EditorialAgent:
        if not self.settings.editorial_enabled:
            raise EditorialDisabled(
                "editorial_disabled: validate the P0 runtime before enabling unattended calls"
            )
        provider = self.claim.get("editorial_provider")
        if provider is not None and provider != provider_for_runtime(
            self.components.editorial_runtime
        ):
            raise ValueError("Editorial runtime differs from the run's provider")
        self.queue.reserve_invocation(
            self.claim["id"], self.claim["lease_token"], str(self.workspace)
        )
        mode = self.queue.account_status(provider).get("credential_mode") if provider else None
        return create_agent(
            self.components,
            self.claim["snapshot"]["model"],
            max_calls=1,
            credential_mode=mode,
            secrets=SecretStore(self.queue.db),
        )

    def select(self) -> tuple[dict[str, Any], str | None]:
        packet = self.artifacts.packet(self.context["packet_artifact_id"])
        recovery = self.context.get(PASS_CONTEXT, {})
        ask_again = recovery.get("action") == ASK_AGAIN
        # Runs prepared before the editor was switched off render as picked instead of staying blocked.
        if (
            not ask_again
            and self._renders_as_picked()
            and (picked := self._as_picked(packet)) is not None
        ):
            return picked, "render"
        if self._without_editor():
            return {
                "disposition": "needs_review",
                "editorial_notice": "as_picked_unavailable",
            }, None
        try:
            agent = self._agent()
        except InvocationBudgetExhausted:
            return {
                "disposition": "reject" if ask_again else "needs_review",
                "editorial_notice": "invocation_budget_exhausted",
            }, None
        decision = (
            agent.select(packet, str(self.workspace), owner_note=recovery["note"])
            if ask_again
            else agent.select(packet, str(self.workspace))
        )
        validate_decision(decision, packet)
        result: dict[str, Any] = {
            "decision": decision.model_dump(),
            "decision_artifact_id": self.artifacts.json(decision.model_dump(), "decision.json"),
            "editorial_execution": getattr(agent, "executions", []),
            "disposition": decision.disposition,
        }
        result["verdicts"] = verdict_history(self.context, result)
        if decision.disposition == "needs_review":
            # An unsure editor still gets a clip made, so the owner makes the call they could not.
            unsure = self._unsure_cut(decision, packet)
            if unsure is not None:
                result["decision"] = unsure.model_dump()
                result["editorial_notice"] = "editor_unsure"
                return result, "render"
        return result, "render" if decision.disposition == "keep" else None

    def _unsure_cut(self, decision: Decision, packet: EvidencePacket) -> Decision | None:
        """The editor's own cut when it would pass as a keep, else the moment as picked. Either way it keeps the
        editor's unsure verdict and reason, so review shows why it hesitated."""
        try:
            validate_decision(decision.model_copy(update={"disposition": "keep"}), packet)
            return decision
        except ValueError:
            picked = self._as_picked(packet)
        if picked is None:
            return None
        fallback = Decision.model_validate(picked["decision"])
        return fallback.model_copy(
            update={
                "disposition": "needs_review",
                "reason": decision.reason,
                "concerns": decision.concerns,
            }
        )

    def render(self) -> tuple[dict[str, Any], str | None]:
        if self.claim.get("owner_edit_decision") is not None:
            return self.render_owner_edit(), None
        over_editor_pass = self.context.get(PASS_CONTEXT, {}).get("action") == MAKE_CLIP
        packet_id = self.context["packet_artifact_id"]
        if not over_editor_pass:
            packet_id = self.context.get("preview_packet_artifact_id", packet_id)
        packet = self.artifacts.packet(packet_id)
        if over_editor_pass:
            picked = self._as_picked(packet, over_editor_pass=True)
            if picked is None:
                raise ValueError("The recorded moment has no sampled evidence to render from")
            decision = Decision.model_validate({**picked["decision"], "reason": OWNER_PASS_REASON})
            validate_decision(decision, packet, max_duration_ms=SOURCE_WINDOW_MAX_MS)
        else:
            decision = Decision.model_validate(self.context["decision"])
            validate_decision(decision, packet)
        preference = self.settings.default_clip_layout
        scan_id = (self.claim["source_metadata"].get("origin") or {}).get("scan_id")
        with self.queue.db.connection() as connection:
            if scan_id:
                preference = recording_clip_layout(connection, scan_id) or preference
            # A re-render keeps the custom layout the run first rendered with, even if it was edited since.
            saved = self.context.get("layout_spec")
            spec = (
                CustomLayoutSpec.model_validate(saved)
                if saved
                else custom_layout_spec(connection, preference)
            )
        if preference in FRAMED_LAYOUTS or (spec is not None and spec.uses_webcam):
            packet = with_recording_box(
                packet, *(recording_box(self.queue.db, self.claim["run_id"]) or (None, None))
            )
        decision, spec = choose_layout(
            decision,
            packet,
            preference,
            spec,
            max_duration_ms=clip_duration_limit(self.context),
        )
        transcript = Transcript.model_validate(
            self.artifacts.load(self.context["transcript_artifact_id"])
        )
        source = self.artifacts.store.path_for(self.claim["source_metadata"]["media_artifact_id"])
        clip, preview = render_preview(
            source,
            transcript,
            decision,
            packet,
            create_renderer(self.components),
            self.workspace / f"revision-{self.claim['revision']}",
            spec,
            FontLibrary(self.settings.font_root),
        )
        technical = validate_render(clip, decision.end_ms - decision.start_ms)
        return {
            "clip_artifact_id": self.artifacts.put(clip, "video"),
            "technical": technical.__dict__,
            "decision": decision.model_dump(),
            "layout_spec": spec.model_dump() if spec is not None else None,
            "preview_packet_artifact_id": self.artifacts.persist_packet(preview, "preview.json"),
            **({"verdicts": verdict_history(self.context, {})} if over_editor_pass else {}),
            **self._after_render(),
        }, self._stage_after_render()

    def _stage_after_render(self) -> str | None:
        # A clip rendered as picked has no editor to assess it; the owner reviews it directly.
        if self.context.get("editorial_mode") == "off" or self.context.get(PASS_CONTEXT):
            return None
        return "assess"

    def _after_render(self) -> dict[str, Any]:
        return {"disposition": "ready_for_review"} if self._stage_after_render() is None else {}

    def render_owner_edit(self) -> dict[str, Any]:
        packet = with_recording_box(
            self.artifacts.packet(self.context["packet_artifact_id"]),
            *(recording_box(self.queue.db, self.claim["run_id"]) or (None, None)),
        )
        # A box the owner set for this clip wins over its recording's.
        if (clip_box := self.claim.get("owner_edit_webcam_box")) is not None:
            packet = with_recording_box(
                packet, NormalizedRectangle.model_validate(clip_box), "owner"
            )
        decision = Decision.model_validate(self.claim["owner_edit_decision"])
        validate_decision(decision, packet, clip_duration_limit(self.context))
        # An edit keeps the run's custom layout unless it chooses another layout.
        saved = self.context.get("layout_spec")
        previous = self.context.get("decision") or {}
        spec = (
            CustomLayoutSpec.model_validate(saved)
            if saved and decision.layout == previous.get("layout")
            else None
        )
        transcript = Transcript.model_validate(
            self.artifacts.load(self.context["transcript_artifact_id"])
        )
        if (captions := self.claim["owner_edit_captions"]) is not None:
            transcript = transcript.model_copy(
                update={"words": [Word.model_validate(cue) for cue in captions]}
            )
        source = self.artifacts.store.path_for(self.claim["source_metadata"]["media_artifact_id"])
        clip = render_clip(
            source,
            transcript,
            decision,
            create_renderer(self.components),
            self.workspace / f"revision-{self.claim['revision']}",
            packet.framing,
            spec,
            FontLibrary(self.settings.font_root),
        )
        technical = validate_render(clip, decision.end_ms - decision.start_ms)
        return {
            "clip_artifact_id": self.artifacts.put(clip, "video"),
            "technical": technical.__dict__,
            "decision": decision.model_dump(),
            "layout_spec": spec.model_dump() if spec is not None else None,
            "disposition": "ready_for_review",
        }

    def assess(self) -> tuple[dict[str, Any], str | None]:
        packet = self.artifacts.packet(self.context["preview_packet_artifact_id"])
        decision = Decision.model_validate(self.context["decision"])
        try:
            agent = self._agent()
        except InvocationBudgetExhausted:
            exhausted: dict[str, Any] = {
                "disposition": "needs_review",
                "assessment": {
                    "packet_id": packet.packet_id,
                    "outcome": "needs_review",
                    "reason": "Invocation budget exhausted; owner review required",
                    "replacement": None,
                },
            }
            exhausted["verdicts"] = verdict_history(self.context, exhausted)
            return exhausted, None
        assessment = agent.assess(packet, decision, str(self.workspace))
        replacement = validate_assessment(assessment, packet)
        result: dict[str, Any] = {
            "assessment": assessment.model_dump(),
            "editorial_execution": getattr(agent, "executions", []),
            "disposition": assessment_disposition(assessment),
        }
        if replacement is not None:
            if self.queue.reserve_rerender(self.claim["id"], self.claim["lease_token"]):
                result["decision"] = replacement.model_dump()
                result["verdicts"] = verdict_history(self.context, result)
                return result, "render"
            result["disposition"] = "needs_review"
        result["verdicts"] = verdict_history(self.context, result)
        return result, None

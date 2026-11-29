import subprocess
from pathlib import Path

from clip_factory.features.editorial import (
    Decision,
    EditorialAgent,
    EvidencePacket,
    PreviewAssessment,
    validate_decision,
)
from clip_factory.features.jobs import QueuePolicy
from clip_factory.features.processing import (
    BUNDLED_FONTS,
    CUSTOM_LAYOUT,
    DEFAULT_CLIP_LAYOUT,
    FRAMED_LAYOUTS,
    UNFRAMED_LAYOUT_FALLBACK,
    ClipLayoutPreference,
    ClipRenderer,
    CustomLayoutSpec,
    FontLibrary,
    FramingPlan,
    Transcript,
    custom_layout_id,
    sample_frames,
    validate_render,
)
from clip_factory.features.storage import ArtifactStore
from clip_factory.limits import EDITOR_CLIP_MAX_MS


def apply_clip_layout(
    decision: Decision,
    packet: EvidencePacket,
    preference: ClipLayoutPreference,
    *,
    max_duration_ms: int = EDITOR_CLIP_MAX_MS,
) -> Decision:
    if preference == DEFAULT_CLIP_LAYOUT or custom_layout_id(preference) is not None:
        return decision
    layout = (
        UNFRAMED_LAYOUT_FALLBACK
        if preference in FRAMED_LAYOUTS and not (packet.framing and packet.framing.supported)
        else preference
    )
    updated = decision.model_copy(update={"layout": layout})
    validate_decision(updated, packet, max_duration_ms)
    return updated


def choose_layout(
    decision: Decision,
    packet: EvidencePacket,
    preference: ClipLayoutPreference,
    spec: CustomLayoutSpec | None,
    *,
    max_duration_ms: int = EDITOR_CLIP_MAX_MS,
) -> tuple[Decision, CustomLayoutSpec | None]:
    """The decision and custom layout a render uses. A custom layout keeps the editor's own layout in the
    decision as its fallback; one that needs the webcam falls back to the unframed layout without usable framing,
    as the built-in facecam layouts do. A preference naming a deleted layout leaves the editor's choice."""
    if spec is None:
        return apply_clip_layout(
            decision, packet, preference, max_duration_ms=max_duration_ms
        ), None
    if spec.uses_webcam and not (packet.framing and packet.framing.supported):
        return apply_clip_layout(
            decision, packet, UNFRAMED_LAYOUT_FALLBACK, max_duration_ms=max_duration_ms
        ), None
    return decision, spec


def render_preview(
    source: Path,
    transcript: Transcript,
    decision: Decision,
    packet: EvidencePacket,
    renderer: ClipRenderer,
    directory: Path,
    layout_spec: CustomLayoutSpec | None = None,
    fonts: FontLibrary = BUNDLED_FONTS,
) -> tuple[Path, EvidencePacket]:
    clip = render_clip(
        source, transcript, decision, renderer, directory, packet.framing, layout_spec, fonts
    )
    return clip, _preview_packet(clip, decision, packet, directory)


def render_clip(
    source: Path,
    transcript: Transcript,
    decision: Decision,
    renderer: ClipRenderer,
    directory: Path,
    framing: FramingPlan | None = None,
    layout_spec: CustomLayoutSpec | None = None,
    fonts: FontLibrary = BUNDLED_FONTS,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    framed = decision.layout in FRAMED_LAYOUTS if layout_spec is None else layout_spec.uses_webcam
    clip = renderer.render(
        source,
        transcript,
        decision.start_ms,
        decision.end_ms,
        decision.title,
        CUSTOM_LAYOUT if layout_spec is not None else decision.layout,
        directory,
        framing=framing if framed else None,
        layout_spec=layout_spec,
        fonts=fonts,
    )
    duration = decision.end_ms - decision.start_ms
    validate_render(clip, duration)
    return clip


def _preview_packet(
    clip: Path, decision: Decision, packet: EvidencePacket, directory: Path
) -> EvidencePacket:
    maximum_frames = 12
    source_context_frames = 6
    cited_ids = set(decision.evidence_ids)
    prioritized = sorted(packet.frames, key=lambda frame: str(frame["id"]) not in cited_ids)
    cited_count = sum(str(frame["id"]) in cited_ids for frame in packet.frames)
    retained_count = max(source_context_frames, cited_count)
    if retained_count >= maximum_frames:
        raise ValueError("Cited evidence leaves no frame budget for the rendered preview")
    retained = sorted(
        prioritized[:retained_count], key=lambda frame: int(str(frame["timestamp_ms"]))
    )
    frames = sample_frames(
        clip,
        directory / "frames",
        decision.end_ms - decision.start_ms,
        limit=maximum_frames - retained_count,
    )
    for frame in frames:
        frame["id"] = f"preview-{directory.name}-{frame['id']}"
        frame["source_timestamp_ms"] = decision.start_ms + int(str(frame["timestamp_ms"]))
        frame["role"] = "rendered preview; timestamp_ms is relative to the edit"
    preview = packet.model_copy(update={"frames": [*retained, *frames]})
    (directory / "preview-packet.json").write_text(
        preview.model_dump_json(indent=2), encoding="utf-8"
    )
    return preview


def edit_until_review(
    source: Path,
    transcript: Transcript,
    decision: Decision,
    packet: EvidencePacket,
    renderer: ClipRenderer,
    agent: EditorialAgent,
    store: ArtifactStore,
    work: Path,
) -> dict[str, object]:
    result: dict[str, object] = {}

    # Offline runs honor the same editorial budgets as the durable service defaults.
    policy = QueuePolicy()
    maximum_revisions = policy.max_rerenders + 1
    maximum_calls = policy.max_invocations_per_source
    evidence_catalog = {str(frame["id"]): dict(frame) for frame in packet.frames}
    result["evidence_catalog"] = evidence_catalog
    for revision in range(maximum_revisions):
        try:
            directory = work / f"revision-{revision}"
            clip = render_clip(source, transcript, decision, renderer, directory, packet.framing)
            result.update(
                clip_artifact_id=store.put_file(clip),
                decision=decision.model_dump(),
                revision=revision,
            )
            result["post_caption"] = (
                decision.caption
                + "\n\nSource: "
                + str(packet.source_credit.get("creator", ""))
                + "\n"
                + str(packet.source_credit.get("original_url", ""))
            )
            preview = _preview_packet(clip, decision, packet, directory)
            for frame in preview.frames:
                identity = str(frame["id"])
                if identity in evidence_catalog and evidence_catalog[identity] != frame:
                    raise ValueError("Evidence identity changed between revisions")
                evidence_catalog[identity] = dict(frame)
            assessment = agent.assess(preview, decision, str(work / "editorial"))
            replacement = validate_assessment(assessment, preview)
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            result.update(status="needs_review", error=str(error))
            break
        result.update(assessment=assessment.model_dump(), status=assessment_disposition(assessment))
        if replacement is None:
            break
        if revision == maximum_revisions - 1 or agent.calls >= maximum_calls:
            result["status"] = "needs_review"
            break
        decision = replacement
        packet = preview
    return result


def validate_assessment(assessment: PreviewAssessment, packet: EvidencePacket) -> Decision | None:
    """Validate a preview assessment and return its renderable replacement when revising."""
    if assessment.packet_id != packet.packet_id:
        raise ValueError("Preview assessment belongs to another source")
    if assessment.outcome != "revise":
        return None
    replacement = assessment.replacement
    if replacement is None:
        raise ValueError("Revision request requires a replacement edit")
    validate_decision(replacement, packet)
    if replacement.disposition != "keep":
        raise ValueError("Replacement is not a renderable edit")
    return replacement


def assessment_disposition(assessment: PreviewAssessment) -> str:
    return "ready_for_review" if assessment.outcome == "accept" else assessment.outcome

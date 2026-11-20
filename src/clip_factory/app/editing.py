from pathlib import Path

from clip_factory.features.editorial import (
    Decision,
    EditorialAgent,
    EvidencePacket,
    validate_decision,
)
from clip_factory.features.processing import (
    ClipRenderer,
    Transcript,
    sample_frames,
    validate_render,
)
from clip_factory.features.storage import ArtifactStore


def render_preview(
    source: Path,
    transcript: Transcript,
    decision: Decision,
    packet: EvidencePacket,
    renderer: ClipRenderer,
    directory: Path,
) -> tuple[Path, EvidencePacket]:
    directory.mkdir(parents=True, exist_ok=True)
    clip = renderer.render(
        source,
        transcript,
        decision.start_ms,
        decision.end_ms,
        decision.title,
        decision.layout,
        directory,
    )
    duration = decision.end_ms - decision.start_ms
    validate_render(clip, duration)
    frames = sample_frames(clip, directory / "frames", duration, limit=6)
    for frame in frames:
        frame["id"] = "preview-" + str(frame["id"])
        frame["source_timestamp_ms"] = decision.start_ms + int(str(frame["timestamp_ms"]))
        frame["role"] = "rendered preview; timestamp_ms is relative to the edit"
    cited_ids = set(decision.evidence_ids)
    prioritized = sorted(packet.frames, key=lambda frame: str(frame["id"]) not in cited_ids)
    retained = sorted(prioritized[:6], key=lambda frame: int(str(frame["timestamp_ms"])))
    preview = packet.model_copy(update={"frames": [*retained, *frames]})
    (directory / "preview-packet.json").write_text(
        preview.model_dump_json(indent=2), encoding="utf-8"
    )
    return clip, preview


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
    maximum_revisions = 2
    maximum_calls = 3
    for revision in range(maximum_revisions):
        clip, preview = render_preview(
            source, transcript, decision, packet, renderer, work / f"revision-{revision}"
        )
        result.update(
            clip_artifact_id=store.put_file(clip), decision=decision.model_dump(), revision=revision
        )
        assessment = agent.assess(preview, decision, str(work / "editorial"))
        result["post_caption"] = (
            decision.caption
            + "\n\nSource: "
            + str(packet.source_credit.get("creator", ""))
            + "\n"
            + str(packet.source_credit.get("original_url", ""))
        )
        if assessment.packet_id != packet.packet_id:
            raise ValueError("Preview assessment belongs to another source")
        status = "ready_for_review" if assessment.outcome == "accept" else assessment.outcome
        result.update(assessment=assessment.model_dump(), status=status)
        if assessment.outcome != "revise":
            break
        if revision == maximum_revisions - 1 or agent.calls >= maximum_calls:
            result["status"] = "needs_review"
            break
        if assessment.replacement is None:
            raise ValueError("Revision request requires a replacement edit")
        validate_decision(assessment.replacement, preview)
        if assessment.replacement.disposition != "keep":
            raise ValueError("Replacement is not a renderable edit")
        decision = assessment.replacement
    return result

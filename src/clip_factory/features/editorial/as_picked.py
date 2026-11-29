from clip_factory.limits import EDITOR_CLIP_MAX_MS

from .contracts import Decision, EvidencePacket

AS_PICKED_REASON = "Rendered as picked: the AI editor is off, so the owner's pick is the edit."
UNTITLED = "Untitled clip"
MAXIMUM_TITLE_LENGTH = 100


def as_picked_decision(
    packet: EvidencePacket,
    title: str,
    anchor_ms: int | None,
    max_duration_ms: int = EDITOR_CLIP_MAX_MS,
) -> Decision:
    """The owner's picked window as the edit, with no model judging it. A window longer than the clip limit keeps
    the stretch around the moment's peak; captions still come from the transcript at render time."""
    duration = packet.duration_ms
    length = min(duration, max_duration_ms)
    start = 0
    if anchor_ms is not None and length < duration:
        start = min(max(0, anchor_ms - length // 2), duration - length)
    # Evidence ties the decision to this packet; any sampled word or frame will do, since none is being judged.
    evidence = [str(item["id"]) for item in [*packet.transcript, *packet.frames]][:1]
    if not evidence:
        raise ValueError("The picked window has no sampled evidence to render from")
    framed = packet.framing is not None and packet.framing.supported
    return Decision(
        packet_id=packet.packet_id,
        disposition="keep",
        reason=AS_PICKED_REASON,
        start_ms=start,
        end_ms=start + length,
        title=(title.strip() or UNTITLED)[:MAXIMUM_TITLE_LENGTH],
        caption="",
        layout="react" if framed else "blur",
        evidence_ids=evidence,
        concerns=[],
    )

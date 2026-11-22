from clip_factory.features.processing import (
    NormalizedRectangle,
    RecordingBoxOrigin,
    recording_box_plan,
)

from .contracts import EvidencePacket


def with_recording_box(
    packet: EvidencePacket, box: NormalizedRectangle | None, origin: RecordingBoxOrigin | None
) -> EvidencePacket:
    """The packet framed by its recording's webcam box. A box the owner drew always wins; a box detected on another
    clip of the recording only fills in when this clip found none itself. Packets without sampled framing stay as
    they are."""
    framing = packet.framing
    if box is None or origin is None or framing is None or packet.source_digest is None:
        return packet
    if origin == "detected" and framing.supported:
        return packet
    plan = recording_box_plan(
        packet.source_digest,
        framing.source_width,
        framing.source_height,
        [(item.frame_id, item.timestamp_ms) for item in packet.source_frames],
        box,
        origin,
    )
    if plan is None:
        return packet
    return EvidencePacket.model_validate({**packet.model_dump(), "framing": plan.model_dump()})

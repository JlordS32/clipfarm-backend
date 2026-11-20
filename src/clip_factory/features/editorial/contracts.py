from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class EvidencePacket(BaseModel):
    model_config = ConfigDict(extra="forbid")
    packet_id: str
    duration_ms: int
    source_credit: dict[str, object]
    transcript: list[dict[str, object]]
    frames: list[dict[str, object]]
    candidates: list[dict[str, object]]


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    packet_id: str
    disposition: Literal["keep", "reject", "needs_review"]
    reason: str = Field(min_length=1, max_length=1000)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    title: str = Field(max_length=100)
    caption: str = Field(max_length=1000)
    layout: Literal["blur", "fill"]
    evidence_ids: list[str]
    concerns: list[str]


class PreviewAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    packet_id: str
    outcome: Literal["accept", "reject", "revise", "needs_review"]
    reason: str
    replacement: Decision | None


def validate_decision(
    decision: Decision, packet: EvidencePacket, max_duration_ms: int = 60000
) -> None:
    if decision.packet_id != packet.packet_id:
        raise ValueError("Decision belongs to a different packet")
    valid = {str(item["id"]) for item in [*packet.transcript, *packet.frames]}
    if not set(decision.evidence_ids).issubset(valid):
        raise ValueError("Unknown evidence reference")
    if decision.disposition == "keep":
        if not 0 <= decision.start_ms < decision.end_ms <= packet.duration_ms:
            raise ValueError("Edit interval outside source")
        if decision.end_ms - decision.start_ms > max_duration_ms:
            raise ValueError("Edit exceeds duration policy")
        if not decision.title.strip() or not decision.evidence_ids:
            raise ValueError("Keep requires title and supporting evidence")


class EditorialAgent(Protocol):
    calls: int

    def select(self, packet: EvidencePacket, directory: str) -> Decision: ...
    def assess(
        self, packet: EvidencePacket, decision: Decision, directory: str
    ) -> PreviewAssessment: ...

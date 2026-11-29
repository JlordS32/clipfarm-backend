from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from clip_factory.features.editorial import Decision, EvidencePacket, validate_decision
from clip_factory.features.processing import SMALLEST_WEBCAM_SIDE, ClipLayout, NormalizedRectangle
from clip_factory.limits import EDITOR_CLIP_MAX_MS, SOURCE_WINDOW_MAX_MS

MAX_CAPTION_CUES = 500
MAX_CUE_CHARACTERS = 200
MAX_POST_CAPTION_CHARACTERS = 1000
MAX_NOTES_CHARACTERS = 2000
# The editor's own title limit, so an owner title fits the same title band.
MAX_TITLE_CHARACTERS = 100
MAX_EDIT_KEY_CHARACTERS = 200
MINIMUM_CUE_MS = 10


class CaptionCue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    start_ms: int = Field(ge=0, lt=SOURCE_WINDOW_MAX_MS)
    end_ms: int = Field(gt=0, le=SOURCE_WINDOW_MAX_MS)
    text: str = Field(min_length=1, max_length=MAX_CUE_CHARACTERS)

    @model_validator(mode="after")
    def validate_cue(self) -> Self:
        if self.end_ms - self.start_ms < MINIMUM_CUE_MS:
            raise ValueError("Caption cue is too short")
        if not self.text.strip() or "\x00" in self.text:
            raise ValueError("Caption cue needs readable text")
        return self


class ClipEditCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    expected_revision_id: int = Field(gt=0)
    start_ms: int | None = Field(default=None, ge=0, lt=SOURCE_WINDOW_MAX_MS)
    end_ms: int | None = Field(default=None, gt=0, le=SOURCE_WINDOW_MAX_MS)
    layout: ClipLayout | None = None
    title: str | None = Field(default=None, min_length=1, max_length=MAX_TITLE_CHARACTERS)
    caption: str | None = Field(default=None, max_length=MAX_POST_CAPTION_CHARACTERS)
    captions: list[CaptionCue] | None = Field(default=None, max_length=MAX_CAPTION_CUES)
    notes: str | None = Field(default=None, min_length=1, max_length=MAX_NOTES_CHARACTERS)
    # Where the streamer's camera is in this clip, when it differs from the recording's box.
    webcam_box: NormalizedRectangle | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        if not self.changes():
            raise ValueError("Supply at least one edit or note")
        box = self.webcam_box
        if box is not None and (
            box.width < SMALLEST_WEBCAM_SIDE or box.height < SMALLEST_WEBCAM_SIDE
        ):
            raise ValueError("Webcam box is too small")
        if self.notes is not None and (not self.notes.strip() or "\x00" in self.notes):
            raise ValueError("Notes must contain readable text")
        if self.caption is not None and "\x00" in self.caption:
            raise ValueError("Post caption contains an invalid character")
        if self.title is not None and (
            not self.title.strip() or any(character < " " for character in self.title)
        ):
            raise ValueError("Title must be one line of readable text")
        previous_end = 0
        for cue in self.captions or []:
            if cue.start_ms < previous_end:
                raise ValueError("Caption cues must be in time order without overlaps")
            previous_end = cue.end_ms
        return self

    def changes(self) -> dict[str, object]:
        return self.model_dump(exclude={"expected_revision_id"}, exclude_none=True)


def allowed_layouts(packet: EvidencePacket) -> tuple[ClipLayout, ...]:
    return (
        ("blur", "fill", "react", "stack")
        if packet.framing and packet.framing.supported
        else (
            "blur",
            "fill",
        )
    )


def owner_edit_decision(
    base: Decision,
    command: ClipEditCommand,
    packet: EvidencePacket,
    *,
    max_duration_ms: int = EDITOR_CLIP_MAX_MS,
) -> Decision:
    valid_ids = {str(item["id"]) for item in [*packet.transcript, *packet.frames]}
    retained_ids = [item for item in base.evidence_ids if item in valid_ids]
    if not retained_ids:
        retained_ids = sorted(valid_ids)[:1]
    decision = Decision.model_validate(
        {
            **base.model_dump(),
            **command.model_dump(
                include={"start_ms", "end_ms", "layout", "title", "caption"}, exclude_none=True
            ),
            "reason": "Owner requested a revision",
            "evidence_ids": retained_ids,
        }
    )
    validate_decision(decision, packet, max_duration_ms)
    for cue in command.captions or []:
        if cue.end_ms > packet.duration_ms:
            raise ValueError("Caption cue extends beyond the source")
    return decision

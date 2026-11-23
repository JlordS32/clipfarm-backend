from pydantic import BaseModel, ConfigDict, Field, field_validator

from clip_factory.features.processing import CustomLayoutSpec

# A preview frame can come from anywhere in a 12-hour recording, the longest a scan covers.
MAXIMUM_PREVIEW_OFFSET_MS = 12 * 60 * 60 * 1000

MAXIMUM_NAME_LENGTH = 80
MAXIMUM_LAYOUTS = 50


def _trimmed_name(value: str) -> str:
    name = " ".join(value.split())
    if not name:
        raise ValueError("Layout name is required")
    return name


class LayoutCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str = Field(min_length=1, max_length=MAXIMUM_NAME_LENGTH)
    spec: CustomLayoutSpec

    @field_validator("name")
    @classmethod
    def trimmed(cls, value: str) -> str:
        return _trimmed_name(value)


class LayoutUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str | None = Field(default=None, min_length=1, max_length=MAXIMUM_NAME_LENGTH)
    spec: CustomLayoutSpec | None = None

    @field_validator("name")
    @classmethod
    def trimmed(cls, value: str | None) -> str | None:
        return None if value is None else _trimmed_name(value)


class LayoutPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    spec: CustomLayoutSpec
    # The recording whose clip footage and webcam box the preview uses; without one a test card is drawn.
    scan_id: str | None = Field(default=None, min_length=1, max_length=200)
    at_ms: int = Field(default=0, ge=0, le=MAXIMUM_PREVIEW_OFFSET_MS)

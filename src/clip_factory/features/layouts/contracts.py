from pydantic import BaseModel, ConfigDict, Field, field_validator

from clip_factory.features.processing import CustomLayoutSpec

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

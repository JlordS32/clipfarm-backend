from pydantic import BaseModel, ConfigDict, Field

from clip_factory.features.editorial import MODEL_PATTERN, RUNTIME_POLICY_VERSION
from clip_factory.features.processing import DEFAULT_CLIP_LAYOUT, ClipLayoutPreference
from clip_factory.features.providers import DEFAULT_SOURCE_QUALITY, SourceQuality

RUNTIME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
MAXIMUM_MANUAL_CLIPS = 200
MAXIMUM_RUNNING_SCANS = 8
MAXIMUM_MEDIA_SLOTS = 64


class OperationalSettings(BaseModel):
    """Settings the owner may change while the service runs; secrets and paths stay in .env."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    editorial_enabled: bool
    # Finished recordings are named by the AI editor, when it is on and ready.
    editorial_naming: bool = True
    # Watching configured channels and recording them when live; off until the owner turns it on.
    live_enabled: bool = False
    default_model: str = Field(pattern=MODEL_PATTERN)
    editorial_runtime: str = Field(default=RUNTIME_POLICY_VERSION, pattern=RUNTIME_PATTERN)
    default_clip_layout: ClipLayoutPreference = DEFAULT_CLIP_LAYOUT
    source_quality: SourceQuality = DEFAULT_SOURCE_QUALITY
    manual_max_clips: int = Field(ge=1, le=MAXIMUM_MANUAL_CLIPS)
    max_running_scans: int = Field(ge=1, le=MAXIMUM_RUNNING_SCANS)
    max_running_prepare: int = Field(ge=1, le=MAXIMUM_MEDIA_SLOTS)
    max_running_render: int = Field(ge=1, le=MAXIMUM_MEDIA_SLOTS)
    max_running_media: int = Field(ge=1, le=MAXIMUM_MEDIA_SLOTS)


class SettingsPatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    editorial_enabled: bool | None = None
    editorial_naming: bool | None = None
    live_enabled: bool | None = None
    default_model: str | None = Field(default=None, pattern=MODEL_PATTERN)
    editorial_runtime: str | None = Field(default=None, pattern=RUNTIME_PATTERN)
    default_clip_layout: ClipLayoutPreference | None = None
    source_quality: SourceQuality | None = None
    manual_max_clips: int | None = Field(default=None, ge=1, le=MAXIMUM_MANUAL_CLIPS)
    max_running_scans: int | None = Field(default=None, ge=1, le=MAXIMUM_RUNNING_SCANS)
    max_running_prepare: int | None = Field(default=None, ge=1, le=MAXIMUM_MEDIA_SLOTS)
    max_running_render: int | None = Field(default=None, ge=1, le=MAXIMUM_MEDIA_SLOTS)
    max_running_media: int | None = Field(default=None, ge=1, le=MAXIMUM_MEDIA_SLOTS)

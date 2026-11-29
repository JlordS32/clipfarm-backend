import hashlib
from collections.abc import Callable
from typing import Any, Self

from psycopg import Connection
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from clip_factory.features.editorial import (
    MODEL_PATTERN,
    RUNTIME_POLICY_VERSION,
    editorial_runtime_for_model,
)
from clip_factory.features.jobs import JobQueue
from clip_factory.features.providers import SourceQuality, canonical_recording_url
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

from .submission import pipeline_snapshot

MAXIMUM_OFFSET_MS = 7 * 24 * 60 * 60 * 1000


class VideoLinkImport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    url: str = Field(min_length=1, max_length=2000)
    model: str = Field(pattern=MODEL_PATTERN)
    start_ms: int = Field(default=0, ge=0, le=MAXIMUM_OFFSET_MS)
    end_ms: int | None = Field(default=None, gt=0, le=MAXIMUM_OFFSET_MS)
    # None follows the owner's setting when the job is submitted.
    max_height: SourceQuality | None = None

    @field_validator("url")
    @classmethod
    def canonical_url(cls, value: str) -> str:
        return canonical_recording_url(value)

    @model_validator(mode="after")
    def bounded_window(self) -> Self:
        if self.end_ms is not None and not 0 < self.end_ms - self.start_ms <= SOURCE_WINDOW_MAX_MS:
            raise ValueError("Select a window of at most 120 seconds")
        return self

    def source_window(self) -> dict[str, str | int | None]:
        return self.model_dump(exclude={"model"})


def submit_video_link(
    queue: JobQueue,
    request: VideoLinkImport,
    key: str,
    *,
    detector_id: str,
    ranker_id: str,
    editorial_runtime: str = RUNTIME_POLICY_VERSION,
    origin: dict[str, object] | None = None,
    admission_guard: Callable[[Connection[dict[str, Any]]], None] | None = None,
) -> dict[str, object]:
    if not key.strip():
        raise ValueError("An idempotency key is required")
    source_id = hashlib.sha256(request.model_dump_json(exclude={"model"}).encode()).hexdigest()
    metadata: dict[str, object] = {"video_link": request.source_window()}
    if origin is not None:
        metadata["origin"] = origin
    return queue.submit(
        source_id,
        metadata,
        pipeline_snapshot(
            request.model,
            detector_id=detector_id,
            ranker_id=ranker_id,
            editorial_runtime=editorial_runtime_for_model(request.model, editorial_runtime),
        ),
        request.url,
        key,
        admission_guard=admission_guard,
    )

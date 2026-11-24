from dataclasses import asdict
from typing import Any

from fastapi import FastAPI
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from clip_factory.infrastructure.database import Database

from .artifacts import ARTIFACT_ID, FilesystemArtifactStore
from .deletion import OwnerDeletion

CLIP_CLEAR_PATH = "/v1/storage/clips/clear"


class ClearClips(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rendered_from: AwareDatetime | None = None
    rendered_before: AwareDatetime
    selection: str = Field(pattern=ARTIFACT_ID)


def register_storage_routes(app: FastAPI, db: Database, store: FilesystemArtifactStore) -> None:
    removals = OwnerDeletion(db, store)

    @app.get("/v1/storage")
    def storage_usage() -> dict[str, int | None]:
        used = store.used_bytes()
        limit = store.max_bytes
        return {
            "used_bytes": used,
            "limit_bytes": limit,
            "available_bytes": None if limit is None else max(0, limit - used),
        }

    @app.get(CLIP_CLEAR_PATH)
    def preview_clip_clear(rendered_from: AwareDatetime | None = None) -> dict[str, Any]:
        return asdict(removals.preview_clip_clear(rendered_from))

    @app.post(CLIP_CLEAR_PATH)
    def clear_clips(command: ClearClips) -> dict[str, Any]:
        return removals.clear_clips(command.rendered_from, command.rendered_before, command.selection)

    @app.delete("/v1/clips/{run_id}")
    def delete_clip(run_id: str) -> dict[str, Any]:
        return removals.delete_clip(run_id)

    @app.delete("/v1/jobs/{run_id}")
    def delete_run(run_id: str) -> dict[str, Any]:
        return removals.delete_run(run_id)

    @app.delete("/v1/scans/{scan_id}")
    def delete_recording(scan_id: str) -> dict[str, Any]:
        return removals.delete_recording(scan_id)

from typing import Any

from fastapi import FastAPI

from clip_factory.infrastructure.database import Database

from .artifacts import FilesystemArtifactStore
from .deletion import OwnerDeletion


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

    @app.delete("/v1/clips/{run_id}")
    def delete_clip(run_id: str) -> dict[str, Any]:
        return removals.delete_clip(run_id)

    @app.delete("/v1/jobs/{run_id}")
    def delete_run(run_id: str) -> dict[str, Any]:
        return removals.delete_run(run_id)

    @app.delete("/v1/scans/{scan_id}")
    def delete_recording(scan_id: str) -> dict[str, Any]:
        return removals.delete_recording(scan_id)

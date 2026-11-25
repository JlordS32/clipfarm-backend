from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Query
from starlette.responses import RedirectResponse

from clip_factory.features.streamers import StreamerProfiles

from .contracts import (
    DEFAULT_PAGE_SIZE,
    MAXIMUM_PAGE_SIZE,
    ClipLayoutCommand,
    PickCommand,
    RenameCommand,
    RescanCommand,
    ScanRequest,
    ScanStreamerCommand,
    WebcamBoxCommand,
)
from .listing import RecordingLibraryFilters
from .service import ScanService

MAXIMUM_IDEMPOTENCY_LENGTH = 200


def register_scan_routes(app: FastAPI, scans: ScanService, sanitize: Callable[[Any], Any]) -> None:
    @app.post("/v1/scans", status_code=202)
    def create_scan(
        request: ScanRequest,
        idempotency_key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=MAXIMUM_IDEMPOTENCY_LENGTH),
        ],
    ) -> Any:
        return sanitize(scans.create(request, idempotency_key))

    @app.get("/v1/scans/{scan_id}/poster")
    def scan_poster(scan_id: str) -> RedirectResponse:
        return RedirectResponse(scans.poster(scan_id), status_code=302)

    @app.get("/v1/scans")
    def list_scans(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: datetime | None = None,
        profile_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        # With `before`, the last row's id makes the cursor exact when recordings share a timestamp.
        before_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> Any:
        return sanitize(
            scans.list_scans(
                limit=limit,
                before=before.isoformat() if before else None,
                profile_id=profile_id,
                before_id=before_id,
            )
        )

    @app.get("/v1/scans/library")
    def list_recording_library(filters: Annotated[RecordingLibraryFilters, Query()]) -> Any:
        return sanitize(scans.list_recording_library(filters))

    @app.get("/v1/scans/{scan_id}")
    def get_scan(scan_id: str) -> Any:
        scan = scans.get(scan_id)
        if scan is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        return sanitize(scan)

    @app.post("/v1/scans/{scan_id}/cancel")
    def cancel_scan(scan_id: str) -> Any:
        return sanitize(scans.cancel(scan_id))

    @app.post("/v1/scans/{scan_id}/rescan", status_code=202)
    def rescan(scan_id: str, command: RescanCommand) -> Any:
        return sanitize(scans.rescan(scan_id, command.mode, model=command.model))

    @app.post("/v1/scans/{scan_id}/name")
    def rename_scan(scan_id: str, command: RenameCommand) -> Any:
        return sanitize(scans.rename(scan_id, command.name))

    @app.post("/v1/scans/{scan_id}/webcam")
    def set_webcam_box(scan_id: str, command: WebcamBoxCommand) -> Any:
        return sanitize(scans.set_webcam_box(scan_id, command.box))

    @app.post("/v1/scans/{scan_id}/layout")
    def set_clip_layout(scan_id: str, command: ClipLayoutCommand) -> Any:
        return sanitize(scans.set_clip_layout(scan_id, command.layout))

    @app.post("/v1/scans/{scan_id}/streamer")
    def set_scan_streamer(scan_id: str, command: ScanStreamerCommand) -> Any:
        return sanitize(StreamerProfiles(scans.store.db).attach_scan(scan_id, command.profile_id))

    @app.post("/v1/scans/{scan_id}/picks")
    def pick_candidates(scan_id: str, command: PickCommand) -> Any:
        return sanitize({"results": scans.pick(scan_id, command.candidate_ids)})

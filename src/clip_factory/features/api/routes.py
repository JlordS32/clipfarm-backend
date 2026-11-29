import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import FileResponse

from clip_factory.features.clips import ClipGalleryFilters, ClipReviews
from clip_factory.features.imports import VideoLinkImport, submit_video_link
from clip_factory.features.jobs import ASK_AGAIN, JobGroup, JobQueue, PassRecovery
from clip_factory.features.providers import DEFAULT_SOURCE_QUALITY, SourceQuality
from clip_factory.features.storage import FilesystemArtifactStore

DEFAULT_PAGE_SIZE = 50
MAXIMUM_PAGE_SIZE = 100
MAXIMUM_IDEMPOTENCY_LENGTH = 200
PRIVATE_TEXT = re.compile(
    r"postgres(?:ql)?://[^\s\"'<>]+|(?<![\w])[A-Za-z]:[\\/][^\s\"'<>]*"
    r"|\\\\[^\s\"'<>]+|(?<![\w:/])/(?!/)[^\s\"'<>]+"
)
PRIVATE_FIELDS = frozenset(
    {
        "snapshot",
        "context",
        "error",
        "result",
        "workspace",
        "path",
        "source_path",
        "artifact_root",
        "work_root",
        "database_url",
        "api_token",
        "lease_token",
    }
)


class ReviewCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision_id: int = Field(gt=0)
    action: Literal["approve", "reject", "changes_requested"]


def public_data(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: public_data(item)
            for key, item in value.items()
            if key not in PRIVATE_FIELDS and not key.endswith("_path")
        }
    if isinstance(value, (list, tuple)):
        return [public_data(item) for item in value]
    if isinstance(value, Path):
        return "[private]"
    if isinstance(value, str):
        try:
            parsed = urlsplit(value)
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                if parsed.username is not None or parsed.password is not None:
                    return "[private]"
                return value
        except ValueError:
            pass
        return PRIVATE_TEXT.sub("[private]", value)
    return value


def register_routes(
    app: FastAPI,
    queue: JobQueue,
    reviews: ClipReviews,
    store: FilesystemArtifactStore,
    detector_id: str,
    ranker_id: str,
    editorial_enabled: Callable[[], bool],
    editorial_runtime: Callable[[], str],
    default_editorial_provider: Callable[[], str],
    default_editor: Callable[[], tuple[str, str, str]],
    source_quality: Callable[[], SourceQuality] = lambda: DEFAULT_SOURCE_QUALITY,
) -> None:
    @app.post("/v1/imports", status_code=202)
    def submit_import(
        request: VideoLinkImport,
        idempotency_key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=MAXIMUM_IDEMPOTENCY_LENGTH),
        ],
    ) -> Any:
        if request.max_height is None:
            request = request.model_copy(update={"max_height": source_quality()})
        return public_data(
            submit_video_link(
                queue,
                request,
                idempotency_key,
                detector_id=detector_id,
                ranker_id=ranker_id,
                editorial_runtime=editorial_runtime(),
            )
        )

    @app.get("/v1/jobs")
    def list_jobs(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: datetime | None = None,
        profile_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        group: JobGroup | None = None,
    ) -> Any:
        return public_data(
            queue.list_runs(
                limit=limit,
                before=before.isoformat() if before else None,
                profile_id=profile_id,
                group=group,
            )
        )

    @app.get("/v1/jobs/counts")
    def job_counts(
        profile_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> Any:
        return queue.run_counts(profile_id)

    @app.get("/v1/jobs/{run_id}")
    def get_job(run_id: str) -> Any:
        run = queue.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        return public_data(run)

    @app.post("/v1/jobs/{run_id}/cancel")
    def cancel_job(run_id: str) -> Any:
        return public_data(queue.cancel(run_id))

    @app.post("/v1/jobs/{run_id}/retry")
    def retry_job(run_id: str) -> Any:
        return public_data(queue.retry(run_id))

    @app.post("/v1/jobs/{run_id}/recover-pass", status_code=202)
    def recover_pass(run_id: str, command: PassRecovery) -> Any:
        if command.action == ASK_AGAIN and not editorial_enabled():
            raise HTTPException(status_code=409, detail="Turn on the AI editor in Settings first")
        return public_data(queue.recover_pass(run_id, command))

    @app.get("/v1/clips")
    def list_clips(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: Annotated[int | None, Query(gt=0)] = None,
        profile_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    ) -> Any:
        return public_data(reviews.list_clips(limit=limit, before=before, profile_id=profile_id))

    @app.get("/v1/clips/gallery")
    def list_gallery(filters: Annotated[ClipGalleryFilters, Query()]) -> Any:
        return public_data(reviews.list_gallery(filters))

    @app.get("/v1/clips/{run_id}")
    def get_clip(run_id: str) -> Any:
        clip = reviews.get_clip(run_id)
        if clip is None:
            raise HTTPException(status_code=404, detail="Resource not found")
        return public_data(clip)

    @app.post("/v1/clips/{run_id}/reviews")
    def review_clip(run_id: str, command: ReviewCommand) -> Any:
        return public_data(
            reviews.review(
                run_id, expected_revision_id=command.expected_revision_id, action=command.action
            )
        )

    @app.get("/v1/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str) -> FileResponse:
        artifact = queue.get_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(status_code=404, detail="Artifact not found")
        try:
            path = store.path_for(artifact_id)
        except ValueError:
            raise HTTPException(status_code=404, detail="Artifact not found") from None
        if not path.is_file() or path.resolve().parent != store.root:
            raise HTTPException(status_code=404, detail="Artifact not found")
        media_type = (
            "video/mp4" if artifact["kind"] in {"source", "video"} else "application/octet-stream"
        )
        return FileResponse(
            path,
            media_type=media_type,
            filename=artifact_id,
            content_disposition_type="inline" if media_type == "video/mp4" else "attachment",
        )

    @app.get("/v1/events")
    def events(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: Annotated[int | None, Query(gt=0)] = None,
    ) -> Any:
        return public_data(queue.events(limit=limit, before=before))

    @app.get("/v1/agent/status")
    def agent_status() -> Any:
        accounts = queue.account_statuses()
        provider = default_editorial_provider()
        return public_data(
            {
                **accounts[provider],
                "editorial_enabled": editorial_enabled(),
                "default_provider": provider,
                "providers": list(accounts.values()),
            }
        )

    @app.post("/v1/operations/resume-account")
    def resume_account(
        provider: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
        retry_unresolved: bool = False,
    ) -> Any:
        return public_data(
            queue.resume_account(
                provider or default_editorial_provider(), retry_unresolved=retry_unresolved
            )
        )

    @app.post("/v1/operations/move-waiting-runs")
    def move_waiting_runs(provider: Annotated[str, Query(min_length=1, max_length=100)]) -> Any:
        # Waiting clip jobs follow the editor chosen in Settings: its model, runtime and provider.
        model, runtime, target = default_editor()
        return public_data(queue.move_waiting_runs(provider, target, runtime, model))

import re
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import FileResponse

from clip_factory.features.clips import ClipReviews
from clip_factory.features.imports import SourceCredit, SourceRegistrar
from clip_factory.features.jobs import JobQueue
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
            if (
                parsed.scheme in {"http", "https"}
                and parsed.netloc
                and not parsed.username
                and not parsed.password
            ):
                return value
        except ValueError:
            pass
        return PRIVATE_TEXT.sub("[private]", value)
    return value


def register_routes(
    app: FastAPI,
    queue: JobQueue,
    reviews: ClipReviews,
    registrar: SourceRegistrar,
    store: FilesystemArtifactStore,
    upload_limit_bytes: int,
    editorial_enabled: bool = False,
) -> None:
    @app.post("/v1/imports", status_code=202)
    def submit_import(
        creator: Annotated[str, Form(min_length=1, max_length=200)],
        original_url: Annotated[str, Form(min_length=1, max_length=2000)],
        model: Annotated[str, Form(min_length=1, max_length=200)],
        file: Annotated[UploadFile, File()],
        idempotency_key: Annotated[
            str,
            Header(alias="Idempotency-Key", min_length=1, max_length=MAXIMUM_IDEMPOTENCY_LENGTH),
        ],
    ) -> Any:
        try:
            file.file.seek(0, 2)
            if file.file.tell() > upload_limit_bytes:
                raise HTTPException(status_code=413, detail="Upload too large")
            file.file.seek(0)
            return public_data(
                registrar.submit_stream(
                    file.file,
                    SourceCredit(creator=creator, original_url=original_url),
                    model=model,
                    idempotency_key=idempotency_key,
                )
            )
        finally:
            file.file.close()

    @app.get("/v1/jobs")
    def list_jobs(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: datetime | None = None,
    ) -> Any:
        return public_data(
            queue.list_runs(limit=limit, before=before.isoformat() if before else None)
        )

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

    @app.get("/v1/clips")
    def list_clips(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: Annotated[int | None, Query(gt=0)] = None,
    ) -> Any:
        return public_data(reviews.list_clips(limit=limit, before=before))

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
        media_type = "video/mp4" if artifact["kind"] == "video" else "application/octet-stream"
        return FileResponse(
            path,
            media_type=media_type,
            filename=artifact_id,
            content_disposition_type="inline" if artifact["kind"] == "video" else "attachment",
        )

    @app.get("/v1/events")
    def events(
        limit: Annotated[int, Query(ge=1, le=MAXIMUM_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
        before: Annotated[int | None, Query(gt=0)] = None,
    ) -> Any:
        return public_data(queue.events(limit=limit, before=before))

    @app.get("/v1/agent/status")
    def agent_status() -> Any:
        return public_data({**queue.account_status(), "editorial_enabled": editorial_enabled})

    @app.post("/v1/operations/resume-account")
    def resume_account() -> Any:
        return public_data(queue.resume_account())

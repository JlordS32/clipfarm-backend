import re
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from .contracts import ChannelDefaults, ClientMode
from .service import PublishingService

MAXIMUM_BATCH = 100
# The 11-character ID inside any YouTube video link the owner might paste.
VIDEO_ID = re.compile(r"(?:v=|youtu\.be/|shorts/|^)([A-Za-z0-9_-]{11})(?:[?&#/]|$)")


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_mode: ClientMode = "clipfarm"
    redirect_uri: str = Field(min_length=1, max_length=200)


class CallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=2000)
    state: str = Field(min_length=1, max_length=200)


class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    defaults: ChannelDefaults | None = None
    profile_ids: list[str] | None = Field(default=None, max_length=1000)
    auto_publish: bool | None = None


class PublicationItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(min_length=1, max_length=200)
    revision_id: int = Field(gt=0)
    channel_id: int = Field(gt=0)
    # Checked against YouTube's limits by the service, so a refusal names the field in plain words.
    metadata: dict[str, Any]
    # Hold the upload until then; left out, it goes as soon as possible.
    publish_at: AwareDatetime | None = None


class PublicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str = Field(min_length=8, max_length=100)
    allow_other_channel: bool = False
    items: list[PublicationItem] = Field(min_length=1, max_length=MAXIMUM_BATCH)


class ScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    publish_at: AwareDatetime | None


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    published: bool
    video_url: str | None = Field(default=None, max_length=300)


def register_publishing_routes(
    app: FastAPI, service: PublishingService, sanitize: Callable[[Any], Any]
) -> None:
    @app.get("/v1/publishing/channels")
    def list_channels() -> Any:
        return sanitize(service.overview())

    @app.post("/v1/publishing/youtube/connect")
    def connect(request: ConnectRequest) -> Any:
        return service.connect(request.client_mode, request.redirect_uri)

    @app.post("/v1/publishing/youtube/callback")
    def callback(request: CallbackRequest) -> Any:
        return sanitize(service.complete(request.code, request.state))

    @app.post("/v1/publishing/channels/{channel_id}")
    def update_channel(channel_id: int, request: ChannelUpdate) -> Any:
        return sanitize(
            service.update_channel(
                channel_id, request.defaults, request.profile_ids, request.auto_publish
            )
        )

    @app.delete("/v1/publishing/channels/{channel_id}")
    def disconnect(channel_id: int) -> Any:
        return sanitize(service.disconnect(channel_id))

    @app.get("/v1/clips/{run_id}/publish-draft")
    def draft(run_id: str) -> Any:
        return sanitize(service.draft(run_id))

    @app.get("/v1/clips/{run_id}/publications")
    def publications(run_id: str) -> Any:
        return sanitize(service.publications(run_id))

    @app.post("/v1/publications")
    def queue(request: PublicationRequest) -> Any:
        # Each clip is queued on its own, so one refusal in a gallery batch does not hold back the rest.
        queued: list[Any] = []
        refused: list[dict[str, str]] = []
        for item in request.items:
            try:
                queued.append(
                    service.queue(
                        run_id=item.run_id,
                        revision_id=item.revision_id,
                        channel_id=item.channel_id,
                        metadata=item.metadata,
                        idempotency_key=request.idempotency_key,
                        allow_other_channel=request.allow_other_channel,
                        publish_at=item.publish_at,
                    )
                )
            except (LookupError, ValueError) as error:
                if len(request.items) == 1:
                    raise
                refused.append({"run_id": item.run_id, "reason": str(error)})
        return sanitize({"queued": queued, "refused": refused})

    @app.post("/v1/publications/{publication_id}/retry")
    def retry(publication_id: int) -> Any:
        return sanitize(service.retry(publication_id))

    @app.post("/v1/publications/{publication_id}/schedule")
    def schedule(publication_id: int, request: ScheduleRequest) -> Any:
        return sanitize(service.reschedule(publication_id, request.publish_at))

    @app.post("/v1/publications/{publication_id}/cancel")
    def cancel(publication_id: int) -> Any:
        return sanitize(service.cancel(publication_id))

    @app.post("/v1/publications/{publication_id}/confirm")
    def confirm(publication_id: int, request: ConfirmRequest) -> Any:
        video_id = None
        if request.published and request.video_url:
            match = VIDEO_ID.search(request.video_url.strip())
            if match is None:
                raise ValueError("Paste the link of the Short on YouTube")
            video_id = match.group(1)
        return sanitize(service.confirm(publication_id, request.published, video_id))

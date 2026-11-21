from collections.abc import Callable
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

from .contracts import WatchConfig
from .service import Streamers


class WatchStateCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    scope: Literal["capture", "candidates"] = "capture"


def register_stream_routes(
    app: FastAPI,
    streamers: Streamers,
    status: Callable[[], dict[str, Any]],
    sanitize: Callable[[Any], Any],
) -> None:
    @app.get("/v1/live/status")
    def get_status() -> Any:
        return sanitize(status())

    @app.get("/v1/watches")
    def get_watches() -> Any:
        return sanitize(streamers.list_watches())

    @app.post("/v1/watches", status_code=201)
    def put_watch(config: WatchConfig) -> Any:
        return sanitize(streamers.upsert_watch(config))

    @app.post("/v1/watches/{watch_id}/state")
    def watch_state(watch_id: str, command: WatchStateCommand) -> Any:
        if streamers.get_watch(watch_id) is None:
            raise HTTPException(status_code=404, detail="Watch not found")
        streamers.set_enabled(
            watch_id, command.enabled, candidates_only=command.scope == "candidates"
        )
        return sanitize(streamers.get_watch(watch_id))

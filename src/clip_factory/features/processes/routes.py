from collections.abc import Callable
from typing import Any

from fastapi import FastAPI

from .heartbeats import HeartbeatStore


def register_process_routes(
    app: FastAPI, store: HeartbeatStore, sanitize: Callable[[Any], Any]
) -> None:
    @app.get("/v1/processes")
    def process_status() -> Any:
        return sanitize(store.status())

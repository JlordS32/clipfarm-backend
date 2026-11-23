from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Response

from .contracts import LayoutCreate, LayoutUpdate
from .store import LayoutStore


def register_layout_routes(
    app: FastAPI, layouts: LayoutStore, sanitize: Callable[[Any], Any]
) -> None:
    @app.get("/v1/layouts")
    def list_layouts() -> Any:
        return sanitize(layouts.list())

    @app.post("/v1/layouts", status_code=201)
    def create_layout(command: LayoutCreate) -> Any:
        return sanitize(layouts.create(command))

    @app.get("/v1/layouts/{layout_id}")
    def get_layout(layout_id: str) -> Any:
        return sanitize(layouts.get(layout_id))

    @app.post("/v1/layouts/{layout_id}")
    def update_layout(layout_id: str, command: LayoutUpdate) -> Any:
        return sanitize(layouts.update(layout_id, command))

    @app.delete("/v1/layouts/{layout_id}", status_code=204)
    def delete_layout(layout_id: str) -> Response:
        layouts.delete(layout_id)
        return Response(status_code=204)

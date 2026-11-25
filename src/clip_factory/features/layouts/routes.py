import logging
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Response

from clip_factory.features.processing import (
    CLIP_FONTS,
    DEFAULT_FONT,
    NormalizedRectangle,
    extract_source_frame,
    render_layout_still,
)
from clip_factory.infrastructure.concurrency import ConcurrencyLimit, ConcurrencyLimitReached
from clip_factory.infrastructure.logging import log_event

from .contracts import MAXIMUM_PREVIEW_OFFSET_MS, LayoutCreate, LayoutPreviewRequest, LayoutUpdate
from .store import LayoutStore

# The footage and webcam box of a recording to preview a layout on: the source video of its newest clip, or
# None when it has none yet. The app supplies this so layouts need not depend on the scans feature.
PreviewSource = Callable[[str], tuple[Path | None, NormalizedRectangle | None]]
logger = logging.getLogger(__name__)


def register_layout_routes(
    app: FastAPI,
    layouts: LayoutStore,
    sanitize: Callable[[Any], Any],
    preview_source: PreviewSource,
) -> None:
    # Each preview or frame runs ffmpeg inside the request, so only a couple run at once.
    renders = ConcurrencyLimit(2)
    busy = HTTPException(status_code=429, detail="Preview busy", headers={"Retry-After": "2"})

    @app.get("/v1/layouts")
    def list_layouts() -> Any:
        return sanitize(layouts.list())

    @app.post("/v1/layouts", status_code=201)
    def create_layout(command: LayoutCreate) -> Any:
        return sanitize(layouts.create(command))

    @app.post("/v1/layouts/preview")
    def preview_layout(request: LayoutPreviewRequest) -> Response:
        source, webcam = preview_source(request.scan_id) if request.scan_id else (None, None)
        with tempfile.TemporaryDirectory(prefix="layout-preview-") as scratch:
            try:
                with renders.slot():
                    still = render_layout_still(
                        request.spec,
                        Path(scratch) / "preview.png",
                        source=source,
                        webcam=webcam,
                        at_ms=request.at_ms,
                    )
            except ConcurrencyLimitReached:
                raise busy from None
            except (subprocess.SubprocessError, OSError) as error:
                log_event(logger, logging.WARNING, "layout.preview.failed", reason=error)
                raise ValueError("The preview could not be rendered") from None
            return Response(content=still.read_bytes(), media_type="image/png")

    @app.get("/v1/layouts/frame")
    def source_frame(
        scan_id: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
        at_ms: Annotated[int, Query(ge=0, le=MAXIMUM_PREVIEW_OFFSET_MS)] = 0,
    ) -> Response:
        source = preview_source(scan_id)[0] if scan_id else None
        with tempfile.TemporaryDirectory(prefix="layout-frame-") as scratch:
            try:
                with renders.slot():
                    frame = extract_source_frame(
                        Path(scratch) / "frame.png", source=source, at_ms=at_ms
                    )
            except ConcurrencyLimitReached:
                raise busy from None
            except (subprocess.SubprocessError, OSError) as error:
                log_event(logger, logging.WARNING, "layout.frame.failed", reason=error)
                raise ValueError("The frame could not be read") from None
            return Response(content=frame.read_bytes(), media_type="image/png")

    @app.get("/v1/layouts/fonts")
    def list_fonts() -> Any:
        return {
            "default": DEFAULT_FONT,
            "fonts": [{"id": font.id, "name": font.family} for font in CLIP_FONTS.values()],
        }

    @app.get("/v1/layouts/fonts/{font_id}")
    def font_file(font_id: str) -> Response:
        # Night Studio shows each choice in its own face; only bundled files are served, looked up by ID.
        font = CLIP_FONTS.get(font_id)
        if font is None:
            raise LookupError("Font not found")
        return Response(
            content=font.path.read_bytes(),
            media_type="font/ttf",
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @app.get("/v1/layouts/{layout_id}")
    def get_layout(layout_id: str) -> Any:
        return sanitize(layouts.get(layout_id))

    @app.post("/v1/layouts/{layout_id}")
    def update_layout(layout_id: str, command: LayoutUpdate) -> Any:
        return sanitize(layouts.update(layout_id, command))

    @app.delete("/v1/layouts/{layout_id}")
    def delete_layout(layout_id: str) -> Any:
        layouts.delete(layout_id)
        return {"id": layout_id, "deleted": True}

import logging
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Request, Response

from clip_factory.features.processing import (
    DEFAULT_FONT,
    CustomLayoutSpec,
    FontLibrary,
    FontRejected,
    NormalizedRectangle,
    extract_source_frame,
    font_summary,
    render_layout_still,
)
from clip_factory.features.processing.fonts import MAXIMUM_FONT_BYTES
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
    fonts: FontLibrary,
) -> None:
    def known_fonts(spec: CustomLayoutSpec | None) -> None:
        if spec is not None and not all(fonts.exists(item) for item in spec.typography.font_ids):
            raise ValueError("A font this layout uses was deleted. Choose another font")

    # Each preview or frame runs ffmpeg inside the request, so only a couple run at once.
    renders = ConcurrencyLimit(2)
    busy = HTTPException(status_code=429, detail="Preview busy", headers={"Retry-After": "2"})

    @app.get("/v1/layouts")
    def list_layouts() -> Any:
        return sanitize(layouts.list())

    @app.post("/v1/layouts", status_code=201)
    def create_layout(command: LayoutCreate) -> Any:
        known_fonts(command.spec)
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
                        fonts=fonts,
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
        return {"default": DEFAULT_FONT, "fonts": [font_summary(font) for font in fonts.fonts()]}

    @app.post("/v1/layouts/fonts", status_code=201)
    async def upload_font(request: Request) -> Any:
        # The file arrives as the raw body; it is checked as a font before anything is kept.
        data = await request.body()
        if len(data) > MAXIMUM_FONT_BYTES:
            raise ValueError("Upload a font file up to 8 MB")
        try:
            return font_summary(fonts.add(data))
        except FontRejected as error:
            raise ValueError(str(error)) from None

    @app.get("/v1/layouts/fonts/{font_id}")
    def font_file(font_id: str) -> Response:
        # Night Studio shows each choice in its own face; files are looked up by ID, never by path.
        if not fonts.exists(font_id):
            raise LookupError("Font not found")
        font = fonts.get(font_id)
        return Response(
            content=font.path.read_bytes(),
            media_type="font/otf" if font.path.suffix == ".otf" else "font/ttf",
            headers={"Cache-Control": "private, max-age=86400"},
        )

    @app.delete("/v1/layouts/fonts/{font_id}")
    def delete_font(font_id: str) -> Any:
        used = [
            layout["name"]
            for layout in layouts.list()
            if font_id in CustomLayoutSpec.model_validate(layout["spec"]).typography.font_ids
        ]
        if used:
            raise ValueError(f"{used[0]} uses this font. Choose another font there first")
        fonts.remove(font_id)
        return {"id": font_id, "deleted": True}

    @app.get("/v1/layouts/{layout_id}")
    def get_layout(layout_id: str) -> Any:
        return sanitize(layouts.get(layout_id))

    @app.post("/v1/layouts/{layout_id}")
    def update_layout(layout_id: str, command: LayoutUpdate) -> Any:
        known_fonts(command.spec)
        return sanitize(layouts.update(layout_id, command))

    @app.delete("/v1/layouts/{layout_id}")
    def delete_layout(layout_id: str) -> Any:
        layouts.delete(layout_id)
        return {"id": layout_id, "deleted": True}

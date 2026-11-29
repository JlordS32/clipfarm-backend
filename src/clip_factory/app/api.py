import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse

from clip_factory.app.api_probe import api_model_probe
from clip_factory.app.components import (
    editorial_runtimes_by_provider,
    provider_for_runtime,
    registered_editorial_providers,
)
from clip_factory.app.live.service import live_status
from clip_factory.app.live.settings import LiveSettings
from clip_factory.app.operational import default_editor, effective_settings, environment_summary
from clip_factory.app.publishing import Platforms, build_publishing_service, client_checker
from clip_factory.app.scanning import build_scan_service
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.analytics import register_analytics_routes
from clip_factory.features.api import (
    MINIMUM_TOKEN_LENGTH,
    OwnerBoundary,
    public_data,
    register_routes,
)
from clip_factory.features.automations import (
    Automations,
    AutomationStore,
    register_automation_routes,
)
from clip_factory.features.clips import ClipReviews, register_edit_routes
from clip_factory.features.credentials import SecretService, SecretStore, register_secret_routes
from clip_factory.features.editorial import (
    ApiUsageLedger,
    anthropic_checker,
    compatible_checker,
    openai_checker,
    openrouter_checker,
    register_api_editor_routes,
    register_editorial_provider_routes,
    stored_api_models,
)
from clip_factory.features.events import record_event, register_event_stream_routes
from clip_factory.features.jobs import JobQueue
from clip_factory.features.layouts import LayoutStore, PreviewSource, register_layout_routes
from clip_factory.features.processes import HeartbeatStore, register_process_routes
from clip_factory.features.processing import FontLibrary, NormalizedRectangle
from clip_factory.features.providers import twitch_checker
from clip_factory.features.publishing import register_publishing_routes
from clip_factory.features.quality import register_quality_routes
from clip_factory.features.scans import ScanStore, register_scan_routes
from clip_factory.features.settings import SettingsStore, register_settings_routes
from clip_factory.features.storage import FilesystemArtifactStore, register_storage_routes
from clip_factory.features.streamers import StreamerProfiles, Streamers, register_stream_routes
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import log_event, owner_reason

logger = logging.getLogger(__name__)
_MISSING = "Resource not found"
_CONFLICT = "Command conflicts with current state"
_INVALID = "Invalid request"


def _validation_summary(error: RequestValidationError) -> str:
    parts: list[str] = []
    for item in error.errors():
        location = ".".join(str(part) for part in item.get("loc", ()) if part != "body")
        parts.append(f"{location or 'request'}: {item.get('msg', 'invalid')}")
    shown = "; ".join(parts[:5])
    extra = len(parts) - 5
    if extra > 0:
        shown = f"{shown}; {extra} more"
    return shown or _INVALID


def layout_preview_source(db: Database, store: FilesystemArtifactStore) -> PreviewSource:
    """A recording's newest clip footage and its webcam box, for previewing a layout on real frames."""

    def source(scan_id: str) -> tuple[Path | None, NormalizedRectangle | None]:
        scan = ScanStore(db).get(scan_id)
        if scan is None:
            raise LookupError("Scan not found")
        artifact = scan["webcam_preview_artifact_id"]
        path = store.path_for(artifact) if artifact else None
        box = NormalizedRectangle.model_validate(scan["webcam_box"]) if scan["webcam_box"] else None
        return (path if path is not None and path.is_file() else None), box

    return source


def create_app(settings: ServiceSettings, database: Database | None = None) -> FastAPI:
    if len(settings.api_token) < MINIMUM_TOKEN_LENGTH:
        raise ValueError("API token must contain at least 32 characters")
    previous = settings.api_token_previous
    if previous is not None and (
        len(previous) < MINIMUM_TOKEN_LENGTH or previous == settings.api_token
    ):
        raise ValueError(
            "CLIPFARM_API_TOKEN_PREVIOUS must be another token of at least 32 characters"
        )
    owned_database = database is None
    db = database if database is not None else Database(settings.database_url)
    try:
        db.migrate()
        queue = JobQueue(db, settings.queue_policy(), runtime_provider=provider_for_runtime)
        queue.register_accounts(registered_editorial_providers())
    except Exception:
        if owned_database:
            db.close()
        raise
    store = FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owned_database:
                db.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(
        OwnerBoundary,
        token=settings.api_token,
        previous_token=settings.api_token_previous,
        upload_limit_bytes=settings.upload_limit_bytes,
    )

    @app.exception_handler(LookupError)
    async def missing(request: Request, error: LookupError) -> JSONResponse:
        log_event(
            logger,
            logging.INFO,
            "api.not_found",
            method=request.method,
            path=request.url.path,
            reason=error,
        )
        return JSONResponse({"detail": owner_reason(error, _MISSING)}, status_code=404)

    @app.exception_handler(ValueError)
    async def conflict(request: Request, error: ValueError) -> JSONResponse:
        log_event(
            logger,
            logging.WARNING,
            "api.rejected",
            method=request.method,
            path=request.url.path,
            reason=error,
        )
        return JSONResponse({"detail": owner_reason(error, _CONFLICT)}, status_code=409)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, error: RequestValidationError) -> JSONResponse:
        log_event(
            logger,
            logging.WARNING,
            "api.invalid",
            method=request.method,
            path=request.url.path,
            reason=_validation_summary(error),
        )
        return JSONResponse({"detail": _INVALID}, status_code=422)

    @app.exception_handler(Exception)
    async def failure(request: Request, error: Exception) -> JSONResponse:
        log_event(
            logger,
            logging.ERROR,
            "api.failed",
            method=request.method,
            path=request.url.path,
            reason=error,
        )
        return JSONResponse({"detail": "Service unavailable"}, status_code=503)

    @app.get("/health/live")
    def live() -> dict[str, str]:
        return {"status": "live"}

    # Health checks need no token, so a burst of them reuses one recent database check instead of each opening
    # a connection.
    readiness_reuse_seconds = 2.0
    readiness: dict[str, float | bool] = {"checked_at": float("-inf"), "ready": False}

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        now = time.monotonic()
        if now - float(readiness["checked_at"]) >= readiness_reuse_seconds:
            readiness.update(checked_at=now, ready=db.ready())
        is_ready = bool(readiness["ready"])
        return JSONResponse(
            {"status": "ready" if is_ready else "unavailable"},
            status_code=200 if is_ready else 503,
        )

    register_routes(
        app,
        queue,
        ClipReviews(db),
        store,
        settings.detector_id,
        settings.ranker_id,
        lambda: effective_settings(db, settings).editorial_enabled,
        lambda: effective_settings(db, settings).editorial_runtime,
        lambda: provider_for_runtime(effective_settings(db, settings).editorial_runtime),
        lambda: default_editor(effective_settings(db, settings)),
        lambda: effective_settings(db, settings).source_quality,
    )

    def publish_editorial_check(provider: str) -> None:
        with db.connection() as connection:
            record_event(connection, None, "editorial_provider_checked", {"provider": provider})

    register_editorial_provider_routes(
        app,
        queue.account_statuses,
        editorial_runtimes_by_provider(),
        publish_editorial_check,
        queue.switch_credential_mode,
    )
    live_settings = LiveSettings.from_env(settings)
    live_streamers = Streamers(db, live_settings.observer_policy)
    register_stream_routes(
        app,
        live_streamers,
        lambda: live_status(db, live_settings),
        public_data,
    )
    register_automation_routes(
        app,
        Automations(AutomationStore(db), live_streamers, StreamerProfiles(db)),
        lambda: effective_settings(db, settings).default_model,
        public_data,
    )
    register_scan_routes(
        app,
        build_scan_service(db, settings, lambda: effective_settings(db, settings)),
        public_data,
    )
    register_process_routes(app, HeartbeatStore(db), public_data)
    register_edit_routes(app, db, store, queue.policy, public_data)
    register_event_stream_routes(app, db)
    register_storage_routes(app, db, store)
    register_quality_routes(app, db)
    register_analytics_routes(app, db)
    register_layout_routes(
        app,
        LayoutStore(db),
        public_data,
        layout_preview_source(db, store),
        FontLibrary(settings.font_root),
    )
    secrets = SecretStore(db)
    platforms = Platforms()
    register_secret_routes(
        app,
        SecretService(
            secrets,
            {
                "twitch": twitch_checker(),
                "anthropic": anthropic_checker(),
                "openai": openai_checker(),
                "openrouter": openrouter_checker(),
                "compatible": compatible_checker(),
                "youtube": client_checker(
                    platforms.youtube,
                    "client_id",
                    "client_secret",
                    "Google accepted this OAuth client",
                ),
                "tiktok": client_checker(
                    platforms.tiktok, "client_key", "client_secret", "TikTok accepted this app"
                ),
                "meta": client_checker(
                    platforms.meta, "app_id", "app_secret", "Meta accepted this app"
                ),
            },
        ),
        public_data,
    )
    register_publishing_routes(
        app, build_publishing_service(db, settings, secrets, platforms), public_data
    )
    register_api_editor_routes(app, ApiUsageLedger(db), api_model_probe(secrets), public_data)
    register_settings_routes(
        app,
        SettingsStore(db),
        settings.operational(),
        provider_for_runtime,
        lambda: environment_summary(settings, secrets),
        public_data,
        lambda: stored_api_models(secrets),
    )
    return app

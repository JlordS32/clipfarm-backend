import os
from typing import Any

from psycopg.conninfo import conninfo_to_dict

from clip_factory.app.settings import ServiceSettings
from clip_factory.features.editorial import RUNTIME_POLICY_VERSION
from clip_factory.features.settings import SettingsStore
from clip_factory.infrastructure.database import Database


def effective_settings(database: Database, base: ServiceSettings) -> ServiceSettings:
    # Owner changes saved from the Settings page override the .env defaults on the next read.
    return base.with_operational(SettingsStore(database).effective(base.operational()))


def environment_summary(settings: ServiceSettings) -> dict[str, Any]:
    # Read-only view of bootstrap configuration; never includes secrets or local paths.
    database = conninfo_to_dict(settings.database_url)
    return {
        "database": f"{database.get('host', 'local')}:{database.get('port', 5432)}/{database.get('dbname', '')}",
        "api_token_configured": bool(settings.api_token),
        "twitch_credentials_configured": bool(os.getenv("CLIPFARM_TWITCH_CLIENT_ID")),
        "storage_limit_bytes": settings.storage_limit_bytes,
        "upload_limit_bytes": settings.upload_limit_bytes,
        "editorial_runtime": RUNTIME_POLICY_VERSION,
        "detector_id": settings.detector_id,
        "ranker_id": settings.ranker_id,
    }

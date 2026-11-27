from typing import Any

from psycopg.conninfo import conninfo_to_dict

from clip_factory.app.components import provider_for_runtime
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.credentials import SECRET_GROUPS, SecretStore
from clip_factory.features.editorial import editorial_runtime_for_model
from clip_factory.features.settings import SettingsStore
from clip_factory.infrastructure.database import Database


def default_editor(current: ServiceSettings) -> tuple[str, str, str]:
    """The editor chosen in Settings as (model, runtime, provider); the runtime follows the default model."""
    runtime = editorial_runtime_for_model(current.default_model, current.editorial_runtime)
    return current.default_model, runtime, provider_for_runtime(runtime)


def effective_settings(database: Database, base: ServiceSettings) -> ServiceSettings:
    # Owner changes saved from the Settings page override the .env defaults on the next read.
    return base.with_operational(SettingsStore(database).effective(base.operational()))


def environment_summary(settings: ServiceSettings, secrets: SecretStore) -> dict[str, Any]:
    # Read-only view of bootstrap configuration; never includes secrets or local paths.
    database = conninfo_to_dict(settings.database_url)
    twitch = next(
        item for item in secrets.summaries() if item["group"] == SECRET_GROUPS["twitch"].name
    )
    return {
        "database": f"{database.get('host', 'local')}:{database.get('port', 5432)}/{database.get('dbname', '')}",
        "api_token_configured": bool(settings.api_token),
        "twitch_credentials_configured": twitch["configured"],
        "secrets_key_state": secrets.key_state()[0],
        "storage_limit_bytes": settings.storage_limit_bytes,
        "upload_limit_bytes": settings.upload_limit_bytes,
        "editorial_runtime": settings.editorial_runtime,
        "detector_id": settings.detector_id,
        "ranker_id": settings.ranker_id,
    }

from psycopg.types.json import Jsonb

from clip_factory.features.jobs import record_event
from clip_factory.features.layouts import ensure_layout_preference
from clip_factory.infrastructure.database import Database

from .contracts import OperationalSettings, SettingsPatch


class SettingsStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    def effective(self, defaults: OperationalSettings) -> OperationalSettings:
        # Saved values win over the .env defaults; keys never saved keep following .env.
        with self.db.connection() as connection:
            row = connection.execute("SELECT settings FROM app_settings WHERE id=1").fetchone()
        return self._merge(defaults, row["settings"] if row else {})

    def update(self, defaults: OperationalSettings, patch: SettingsPatch) -> OperationalSettings:
        changes = patch.model_dump(exclude_none=True)
        with self.db.connection() as connection:
            ensure_layout_preference(connection, patch.default_clip_layout)
            row = connection.execute(
                "INSERT INTO app_settings(id,settings) VALUES(1,%s) "
                "ON CONFLICT(id) DO UPDATE SET settings=app_settings.settings || EXCLUDED.settings,"
                "updated_at=now() RETURNING settings",
                (Jsonb(changes),),
            ).fetchone()
            assert row is not None
            result = self._merge(defaults, row["settings"])
            record_event(connection, None, "settings_updated", {"changed": sorted(changes)})
        return result

    @staticmethod
    def _merge(defaults: OperationalSettings, saved: dict[str, object]) -> OperationalSettings:
        known = {
            key: value for key, value in saved.items() if key in OperationalSettings.model_fields
        }
        return OperationalSettings.model_validate({**defaults.model_dump(), **known})

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI

from .contracts import OperationalSettings, SettingsPatch
from .store import SettingsStore


def register_settings_routes(
    app: FastAPI,
    store: SettingsStore,
    defaults: OperationalSettings,
    validate_editorial_runtime: Callable[[str], object],
    environment: Callable[[], dict[str, Any]],
    sanitize: Callable[[Any], Any],
) -> None:
    def view(operational: OperationalSettings) -> Any:
        return sanitize({"operational": operational.model_dump(), "environment": environment()})

    @app.get("/v1/settings")
    def get_settings() -> Any:
        return view(store.effective(defaults))

    @app.post("/v1/settings")
    def update_settings(patch: SettingsPatch) -> Any:
        if patch.editorial_runtime is not None:
            validate_editorial_runtime(patch.editorial_runtime)
        return view(store.update(defaults, patch))

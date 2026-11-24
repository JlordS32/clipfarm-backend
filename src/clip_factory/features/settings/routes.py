from collections.abc import Callable
from typing import Any

from fastapi import FastAPI

from clip_factory.features.editorial import CLAUDE_MODELS, editorial_runtime_for_model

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
        return sanitize({
            "operational": operational.model_dump(),
            "environment": environment(),
            "editorial_models": [
                {"id": model, "label": label} for model, label in CLAUDE_MODELS.items()
            ],
        })

    @app.get("/v1/settings")
    def get_settings() -> Any:
        return view(store.effective(defaults))

    @app.post("/v1/settings")
    def update_settings(patch: SettingsPatch) -> Any:
        if patch.default_model is not None or patch.editorial_runtime is not None:
            current = store.effective(defaults)
            configured = patch.editorial_runtime or current.editorial_runtime
            runtime = editorial_runtime_for_model(patch.default_model or current.default_model, configured)
            if patch.editorial_runtime is not None and patch.editorial_runtime != runtime:
                raise ValueError("Editorial model and runtime must use the same provider")
            validate_editorial_runtime(runtime)
            patch = patch.model_copy(update={"editorial_runtime": runtime})
        return view(store.update(defaults, patch))

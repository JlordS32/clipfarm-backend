from collections.abc import Callable
from typing import Any

from fastapi import FastAPI

from clip_factory.features.editorial import (
    API_MODEL_PREFIX,
    CLAUDE_MODELS,
    editorial_runtime_for_model,
)

from .contracts import OperationalSettings, SettingsPatch
from .store import SettingsStore


def register_settings_routes(
    app: FastAPI,
    store: SettingsStore,
    defaults: OperationalSettings,
    validate_editorial_runtime: Callable[[str], object],
    environment: Callable[[], dict[str, Any]],
    sanitize: Callable[[Any], Any],
    api_models: Callable[[], list[dict[str, str]]] = list,
) -> None:
    def view(operational: OperationalSettings) -> Any:
        return sanitize(
            {
                "operational": operational.model_dump(),
                "environment": environment(),
                "editorial_models": [
                    *({"id": model, "label": label} for model, label in CLAUDE_MODELS.items()),
                    # API models appear only once their provider's key is saved and checked.
                    *api_models(),
                ],
            }
        )

    @app.get("/v1/settings")
    def get_settings() -> Any:
        return view(store.effective(defaults))

    @app.post("/v1/settings")
    def update_settings(patch: SettingsPatch) -> Any:
        if patch.default_model is not None or patch.editorial_runtime is not None:
            current = store.effective(defaults)
            configured = patch.editorial_runtime or current.editorial_runtime
            model = patch.default_model or current.default_model
            runtime = editorial_runtime_for_model(model, configured)
            if model.startswith(API_MODEL_PREFIX) and model not in {
                item["id"] for item in api_models()
            }:
                raise ValueError(
                    "This API model is not available; save and check its key in Settings first"
                )
            if patch.editorial_runtime is not None and patch.editorial_runtime != runtime:
                raise ValueError("Editorial model and runtime must use the same provider")
            validate_editorial_runtime(runtime)
            patch = patch.model_copy(update={"editorial_runtime": runtime})
        return view(store.update(defaults, patch))

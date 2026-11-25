"""API editor models and credentials, read from the credential store the owner fills in Settings."""

import json
import logging
from collections.abc import Callable

from clip_factory.features.credentials import (
    SECRET_GROUPS,
    ManagedValue,
    SecretStore,
    SecretsUnavailable,
)
from clip_factory.infrastructure.logging import log_event

from .models import API_FAMILIES

logger = logging.getLogger(__name__)
MODELS = "models"
PROBED = "probed"
# Compatible servers publish no capabilities: only models that passed a sample-moment test are offered.
SELECTABLE = {group: PROBED if group == "compatible" else MODELS for group in API_FAMILIES}


def _model_list(raw: str | None) -> list[dict[str, str]]:
    try:
        models = json.loads(raw) if raw else []
    except ValueError:
        return []
    if not isinstance(models, list):
        return []
    return [
        {"id": item["id"], "label": item["label"]}
        for item in models
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and isinstance(item.get("label"), str)
    ]


def stored_api_models(store: SecretStore) -> list[dict[str, str]]:
    """Every selectable API model across providers. Empty for providers with no readable key."""
    models: list[dict[str, str]] = []
    for group, managed in SELECTABLE.items():
        try:
            models += _model_list(store.read(SECRET_GROUPS[group]).get(managed))
        except SecretsUnavailable:
            continue
    return models


def mark_probed(store: SecretStore, model: str) -> None:
    """Make a compatible-endpoint model selectable after it passed a sample-moment test."""
    group = SECRET_GROUPS["compatible"]
    values = store.read(group)
    discovered = {item["id"]: item for item in _model_list(values.get(MODELS))}
    probed = _model_list(values.get(PROBED))
    if model in discovered and all(item["id"] != model for item in probed):
        probed.append(discovered[model])
        store.save_managed(group, PROBED, ManagedValue(json.dumps(probed)))


def api_credentials(store: SecretStore, group: str) -> Callable[[], dict[str, str] | None]:
    def read() -> dict[str, str] | None:
        try:
            values = store.read(SECRET_GROUPS[group])
        except SecretsUnavailable as error:
            log_event(
                logger,
                logging.WARNING,
                "editorial.api_key_unavailable",
                group=group,
                state=error.state,
            )
            return None
        fields = SECRET_GROUPS[group].field_names()
        return {name: values[name] for name in fields if name in values} if values else None

    return read


def anthropic_api_key(store: SecretStore) -> Callable[[], str | None]:
    credentials = api_credentials(store, "anthropic")
    return lambda: (credentials() or {}).get("api_key")

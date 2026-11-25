"""API editor models and keys, read from the credential store the owner fills in Settings."""

import json
import logging
from collections.abc import Callable

from clip_factory.features.credentials import SECRET_GROUPS, SecretStore, SecretsUnavailable
from clip_factory.infrastructure.logging import log_event

from .providers.anthropic_api import MODELS

logger = logging.getLogger(__name__)
ANTHROPIC = SECRET_GROUPS["anthropic"]


def stored_api_models(store: SecretStore) -> list[dict[str, str]]:
    """Models the last passed key check listed as able to edit. Empty when no key is saved or readable."""
    try:
        raw = store.read(ANTHROPIC).get(MODELS)
    except SecretsUnavailable:
        return []
    try:
        models = json.loads(raw) if raw else []
    except ValueError:
        return []
    return [
        {"id": item["id"], "label": item["label"]}
        for item in models
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and isinstance(item.get("label"), str)
    ]


def anthropic_api_key(store: SecretStore) -> Callable[[], str | None]:
    def read() -> str | None:
        try:
            return store.read(ANTHROPIC).get("api_key")
        except SecretsUnavailable as error:
            log_event(logger, logging.WARNING, "editorial.api_key_unavailable", state=error.state)
            return None

    return read

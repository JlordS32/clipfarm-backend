"""Checks a pasted Anthropic API key and lists the models it can use as the editor."""

import json
from collections.abc import Callable
from typing import Any

from clip_factory.features.credentials import CheckOutcome, ManagedValue, SecretRefused

from ...models import ANTHROPIC_API_PREFIX

CHECK_TIMEOUT_SECONDS = 15.0
# The editor sends sampled frames and needs schema-bound output, so a model must accept both.
REQUIRED_CAPABILITIES = ("image_input", "structured_outputs")
MODELS = "models"


def _supported(capabilities: Any, name: str) -> bool:
    if hasattr(capabilities, "model_dump"):
        capabilities = capabilities.model_dump()
    entry = capabilities.get(name) if isinstance(capabilities, dict) else None
    return isinstance(entry, dict) and entry.get("supported") is True


def editor_models(client: Any) -> list[dict[str, str]]:
    return [
        {"id": ANTHROPIC_API_PREFIX + model.id, "label": f"{model.display_name} (Anthropic API)"}
        for model in client.models.list(lifecycle=["active"])
        if all(_supported(model.capabilities, name) for name in REQUIRED_CAPABILITIES)
    ]


def anthropic_checker(
    client_factory: Callable[[str], Any] | None = None,
) -> Callable[[dict[str, str]], CheckOutcome]:
    """Listing models is free and proves the key works; it also tells which models can edit."""

    def check(values: dict[str, str]) -> CheckOutcome:
        # Imported on first use: the SDK takes seconds to load.
        import anthropic

        factory = client_factory or (
            lambda key: anthropic.Anthropic(
                api_key=key, timeout=CHECK_TIMEOUT_SECONDS, max_retries=0
            )
        )
        try:
            models = editor_models(factory(values["api_key"]))
        except anthropic.AuthenticationError:
            raise SecretRefused("Anthropic refused this API key") from None
        except anthropic.PermissionDeniedError:
            raise SecretRefused("This Anthropic API key is not allowed to list models") from None
        except anthropic.RateLimitError:
            raise SecretRefused(
                "Anthropic is rate limiting requests; try again in a minute"
            ) from None
        except anthropic.APIConnectionError:
            raise SecretRefused("Could not reach Anthropic") from None
        except anthropic.APIError:
            raise SecretRefused("Anthropic gave an unexpected answer") from None
        if not models:
            raise SecretRefused("No model on this key accepts images and structured output")
        return CheckOutcome(
            f"Anthropic accepted this key; {len(models)} models can edit",
            {MODELS: ManagedValue(json.dumps(models))},
        )

    return check

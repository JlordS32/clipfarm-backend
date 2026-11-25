"""Key checks for OpenAI, OpenRouter and OpenAI-compatible servers, each listing the models they can offer."""

import json
import re
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from clip_factory.features.credentials import CheckOutcome, ManagedValue, SecretRefused

from ...models import API_FAMILIES
from .agent import OPENROUTER_BASE_URL, UNUSED_KEY, default_client

CHECK_TIMEOUT_SECONDS = 15.0
MAXIMUM_LISTING_BYTES = 8 * 1024 * 1024
MODELS = "models"
# OpenAI's listing carries no capabilities. Chat model families take images and JSON schema output;
# audio, realtime, image, embedding, moderation and legacy completion models never do.
OPENAI_CHAT_MODEL = re.compile(r"(gpt-[4-9]|chatgpt-|o[1-9])")
OPENAI_EXCLUDED = re.compile(
    r"audio|realtime|transcribe|tts|image|search|embedding|moderation|instruct|dall-e|whisper|davinci|babbage"
)
Fetch = Callable[[str, str | None], Any]


def _refusal(error: Exception, label: str) -> SecretRefused:
    import openai

    if isinstance(error, openai.AuthenticationError):
        return SecretRefused(f"{label} refused this API key")
    if isinstance(error, openai.PermissionDeniedError):
        return SecretRefused(f"This {label} key is not allowed to list models")
    if isinstance(error, openai.RateLimitError):
        return SecretRefused(f"{label} is rate limiting requests; try again in a minute")
    if isinstance(error, openai.APIConnectionError):
        return SecretRefused(f"Could not reach {label}")
    return SecretRefused(f"{label} gave an unexpected answer")


def _outcome(label: str, models: list[dict[str, str]], noun: str = "can edit") -> CheckOutcome:
    return CheckOutcome(
        f"{label} accepted this key; {len(models)} models {noun}",
        {MODELS: ManagedValue(json.dumps(models))},
    )


def openai_checker(
    client_factory: Callable[[str, str, float], Any] = default_client,
) -> Callable[[dict[str, str]], CheckOutcome]:
    family = API_FAMILIES["openai"]

    def check(values: dict[str, str]) -> CheckOutcome:
        import openai

        try:
            client = client_factory(
                "https://api.openai.com/v1", values["api_key"], CHECK_TIMEOUT_SECONDS
            )
            identifiers = sorted(model.id for model in client.models.list())
        except openai.APIError as error:
            raise _refusal(error, family.label) from None
        models = [
            {"id": family.prefix + model, "label": f"{model} ({family.label})"}
            for model in identifiers
            if OPENAI_CHAT_MODEL.match(model)
            and not OPENAI_EXCLUDED.search(model)
            and family.name.fullmatch(model)
        ]
        if not models:
            raise SecretRefused("No model on this key accepts images and structured output")
        return _outcome(family.label, models)

    return check


def fetch_json(url: str, api_key: str | None) -> Any:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    with urlopen(Request(url, headers=headers), timeout=CHECK_TIMEOUT_SECONDS) as response:
        body = response.read(MAXIMUM_LISTING_BYTES + 1)
    if len(body) > MAXIMUM_LISTING_BYTES:
        raise ValueError("Listing too large")
    return json.loads(body)


def openrouter_checker(fetch: Fetch = fetch_json) -> Callable[[dict[str, str]], CheckOutcome]:
    """OpenRouter's model listing is public, so the key is proved on its own key endpoint first."""
    family = API_FAMILIES["openrouter"]

    def check(values: dict[str, str]) -> CheckOutcome:
        try:
            fetch(f"{OPENROUTER_BASE_URL}/key", values["api_key"])
            listing = fetch(f"{OPENROUTER_BASE_URL}/models", None)
        except HTTPError as error:
            error.close()
            if error.code in {401, 403}:
                raise SecretRefused("OpenRouter refused this API key") from None
            raise SecretRefused("OpenRouter gave an unexpected answer") from None
        except (URLError, OSError):
            raise SecretRefused("Could not reach OpenRouter") from None
        except ValueError:
            raise SecretRefused("OpenRouter gave an unexpected answer") from None
        models = []
        for item in listing.get("data", []) if isinstance(listing, dict) else []:
            identifier = item.get("id") if isinstance(item, dict) else None
            if not isinstance(identifier, str) or not family.name.fullmatch(identifier):
                continue
            inputs = (item.get("architecture") or {}).get("input_modalities") or []
            parameters = item.get("supported_parameters") or []
            if "image" in inputs and (
                "structured_outputs" in parameters or "response_format" in parameters
            ):
                name = item.get("name") if isinstance(item.get("name"), str) else identifier
                models.append(
                    {"id": family.prefix + identifier, "label": f"{name} ({family.label})"}
                )
        if not models:
            raise SecretRefused(
                "OpenRouter lists no model that accepts images and structured output"
            )
        return _outcome(family.label, models)

    return check


def compatible_checker(
    client_factory: Callable[[str, str, float], Any] = default_client,
) -> Callable[[dict[str, str]], CheckOutcome]:
    """Compatible servers publish no capabilities, so listed models still need a sample-moment test."""
    family = API_FAMILIES["compatible"]

    def check(values: dict[str, str]) -> CheckOutcome:
        import openai

        address = urlsplit(values["base_url"])
        if (
            address.scheme not in {"http", "https"}
            or not address.hostname
            or address.query
            or address.fragment
        ):
            raise SecretRefused(
                "The base URL must be an http or https address, such as http://localhost:11434/v1"
            )
        try:
            client = client_factory(
                values["base_url"], values.get("api_key") or UNUSED_KEY, CHECK_TIMEOUT_SECONDS
            )
            identifiers = sorted(model.id for model in client.models.list())
        except openai.APIError as error:
            raise _refusal(error, "The endpoint") from None
        models = [
            {"id": family.prefix + model, "label": f"{model} ({family.label})"}
            for model in identifiers
            if family.name.fullmatch(model)
        ]
        if not models:
            raise SecretRefused("The endpoint lists no models")
        return _outcome("The endpoint", models, "found; test one before using it")

    return check

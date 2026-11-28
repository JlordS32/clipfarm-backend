import re
from dataclasses import dataclass

from clip_factory.limits import NO_EDITOR_MODEL

from .providers.codex.policy import RUNTIME_POLICY_VERSION

# Shared by every request that names an editorial model. API models carry a provider namespace,
# such as api:anthropic/claude-sonnet-5-5, so they can never be mistaken for a subscription CLI model.
MODEL_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$"

CLAUDE_RUNTIME = "claude-tool-free-v1"
CLAUDE_MODEL_PREFIX = "claude-"
CLAUDE_MODELS = {
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-haiku-5-5": "Claude Haiku 5.5",
}

API_MODEL_PREFIX = "api:"


@dataclass(frozen=True)
class ApiFamily:
    """One API provider: its credential group, admission provider, runtime and model namespace."""

    group: str
    label: str
    provider: str
    runtime: str
    name: re.Pattern[str]

    @property
    def prefix(self) -> str:
        return f"{API_MODEL_PREFIX}{self.group}/"


API_FAMILIES = {
    family.group: family
    for family in (
        ApiFamily(
            "anthropic",
            "Anthropic API",
            "anthropic-api",
            "anthropic-api-v1",
            re.compile(r"claude-[a-z0-9.-]{1,80}\Z"),
        ),
        ApiFamily(
            "openai",
            "OpenAI API",
            "openai-api",
            "openai-api-v1",
            re.compile(r"[a-z0-9][a-z0-9.:_-]{0,80}\Z"),
        ),
        ApiFamily(
            "openrouter",
            "OpenRouter",
            "openrouter-api",
            "openrouter-api-v1",
            re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,60}/[A-Za-z0-9][A-Za-z0-9._:-]{0,80}\Z"),
        ),
        ApiFamily(
            "compatible",
            "OpenAI-compatible endpoint",
            "compatible-api",
            "compatible-api-v1",
            re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,120}\Z"),
        ),
    )
}
ANTHROPIC_API = API_FAMILIES["anthropic"]
ANTHROPIC_API_PROVIDER = ANTHROPIC_API.provider
ANTHROPIC_API_RUNTIME = ANTHROPIC_API.runtime
ANTHROPIC_API_PREFIX = ANTHROPIC_API.prefix


def api_model(model: str) -> tuple[ApiFamily, str] | None:
    """The family and provider-side model name of an api: identifier, or None for any other model."""
    if not model.startswith(API_MODEL_PREFIX):
        return None
    group, _, name = model.removeprefix(API_MODEL_PREFIX).partition("/")
    family = API_FAMILIES.get(group)
    if family is None or not family.name.fullmatch(name):
        raise ValueError("Unsupported API editorial model")
    return family, name


def anthropic_api_model(model: str) -> str | None:
    """The Anthropic model name inside an api:anthropic/ identifier, or None for any other model."""
    found = api_model(model) if model.startswith(ANTHROPIC_API_PREFIX) else None
    return found[1] if found else None


def editorial_runtime_for_model(model: str, configured_runtime: str) -> str:
    # A run with no editor never reaches an editorial stage, so it simply belongs to the configured editor.
    if model == NO_EDITOR_MODEL:
        return configured_runtime
    found = api_model(model)
    if found is not None:
        return found[0].runtime
    if model in CLAUDE_MODELS:
        return CLAUDE_RUNTIME
    if model.lower().startswith(CLAUDE_MODEL_PREFIX):
        raise ValueError("Unsupported Claude editorial model")
    api_runtimes = {family.runtime for family in API_FAMILIES.values()}
    if configured_runtime == CLAUDE_RUNTIME or configured_runtime in api_runtimes:
        return RUNTIME_POLICY_VERSION
    return configured_runtime

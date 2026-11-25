import re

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

ANTHROPIC_API_PROVIDER = "anthropic-api"
ANTHROPIC_API_RUNTIME = "anthropic-api-v1"
ANTHROPIC_API_PREFIX = "api:anthropic/"
API_MODEL_PREFIX = "api:"
_ANTHROPIC_MODEL_NAME = re.compile(r"claude-[a-z0-9.-]{1,80}\Z")


def anthropic_api_model(model: str) -> str | None:
    """The Anthropic model name inside an api:anthropic/ identifier, or None for any other model."""
    if not model.startswith(ANTHROPIC_API_PREFIX):
        return None
    name = model.removeprefix(ANTHROPIC_API_PREFIX)
    if not _ANTHROPIC_MODEL_NAME.fullmatch(name):
        raise ValueError("Unsupported Anthropic API model")
    return name


def editorial_runtime_for_model(model: str, configured_runtime: str) -> str:
    if anthropic_api_model(model) is not None:
        return ANTHROPIC_API_RUNTIME
    if model.startswith(API_MODEL_PREFIX):
        raise ValueError("Unsupported API editorial model")
    if model in CLAUDE_MODELS:
        return CLAUDE_RUNTIME
    if model.lower().startswith(CLAUDE_MODEL_PREFIX):
        raise ValueError("Unsupported Claude editorial model")
    if configured_runtime in {CLAUDE_RUNTIME, ANTHROPIC_API_RUNTIME}:
        return RUNTIME_POLICY_VERSION
    return configured_runtime

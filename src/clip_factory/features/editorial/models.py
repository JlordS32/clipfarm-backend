from .providers.codex.policy import RUNTIME_POLICY_VERSION

CLAUDE_RUNTIME = "claude-tool-free-v1"
CLAUDE_MODEL_PREFIX = "claude-"
CLAUDE_MODELS = {
    "claude-sonnet-5-5": "Claude Sonnet 5.5",
    "claude-opus-5-5": "Claude Opus 5.5",
    "claude-haiku-5-5": "Claude Haiku 5.5",
}


def editorial_runtime_for_model(model: str, configured_runtime: str) -> str:
    if model in CLAUDE_MODELS:
        return CLAUDE_RUNTIME
    if model.lower().startswith(CLAUDE_MODEL_PREFIX):
        raise ValueError("Unsupported Claude editorial model")
    if configured_runtime == CLAUDE_RUNTIME:
        return RUNTIME_POLICY_VERSION
    return configured_runtime

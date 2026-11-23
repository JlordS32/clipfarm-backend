import json
import subprocess
from pathlib import Path

CLI_VERSION = "codex-cli 0.154.0"
CODEX_PROVIDER = "codex"
RUNTIME_POLICY_VERSION = "codex-tool-free-v1"
DISABLED_FEATURES = (
    "shell_tool",
    "unified_exec",
    "apps",
    "connectors",
    "plugins",
    "hooks",
    "codex_hooks",
    "plugin_hooks",
    "code_mode_host",
    "code_mode",
    "code_mode_only",
    "browser_use",
    "browser_use_external",
    "computer_use",
    "in_app_browser",
    "image_generation",
    "multi_agent",
    "multi_agent_v2",
    "collab",
    "view_image",
    "memories",
    "memory_tool",
    "skill_search",
    "workspace_dependencies",
    "js_repl",
    "js_repl_tools_only",
    "goals",
    "deferred_executor",
    "request_permissions",
    "request_permissions_tool",
    "request_rule",
    "tool_search",
    "search_tool",
    "tool_suggest",
    "sleep_tool",
    "current_time_reminder",
    "remote_models",
    "responses_websockets",
    "responses_websockets_v2",
    "standalone_web_search",
    "web_search",
    "web_search_cached",
    "web_search_request",
)


def restricted_catalog(
    prefix: list[str], environment: dict[str, str], directory: Path, model: str
) -> Path:
    def inspect(arguments: list[str]) -> str:
        result = subprocess.run(
            prefix + arguments,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=20,
            check=True,
        )
        return result.stdout.strip()

    if inspect(["--version"]) != CLI_VERSION:
        raise RuntimeError("Editorial runtime version is not verified; run the P0 checks")
    catalog = json.loads(inspect(["debug", "models", "--bundled"]))
    matches = [entry for entry in catalog["models"] if entry["slug"] == model]
    if len(matches) != 1:
        raise ValueError("Model is absent from the verified CLI's bundled catalog")
    entry = matches[0]
    # Model profiles can register tools independently of the feature switches.
    entry.update(
        shell_type="disabled",
        apply_patch_tool_type=None,
        tool_mode="direct",
        experimental_supported_tools=[],
        supports_search_tool=False,
    )
    path = directory / "runtime-models.json"
    path.write_text(json.dumps({"models": [entry]}), encoding="utf-8")
    return path


def policy_arguments(catalog: Path) -> list[str]:
    values = {
        "model_catalog_json": str(catalog.resolve()),
        "approval_policy": "never",
        "mcp_servers": {},
        "tools.update_plan.enabled": False,
        "tools.experimental_request_user_input.enabled": False,
        "include_apps_instructions": False,
        "include_environment_context": False,
    }
    arguments: list[str] = []
    for key, value in values.items():
        arguments.extend(["-c", key + "=" + json.dumps(value)])
    for feature in DISABLED_FEATURES:
        arguments.extend(["--disable", feature])
    return arguments


def editorial_arguments(model: str, schema: Path, final: Path, catalog: Path) -> list[str]:
    arguments = [
        "exec",
        "--ignore-user-config",
        "--ignore-rules",
        "--strict-config",
        "--ephemeral",
        "--skip-git-repo-check",
        "--sandbox",
        "read-only",
        "--json",
        "--model",
        model,
        "--output-schema",
        str(schema.resolve()),
        "--output-last-message",
        str(final.resolve()),
        "-c",
        'web_search="disabled"',
        "-c",
        'forced_login_method="chatgpt"',
        "-c",
        'model_provider="openai"',
        "-c",
        "project_doc_max_bytes=0",
        "-c",
        "skills.include_instructions=false",
        "-c",
        "skills.max_context_tokens=1",
        "-c",
        'model_reasoning_effort="low"',
    ]
    arguments.extend(policy_arguments(catalog))
    return arguments

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ...accounts import CLAUDE_PROVIDER, EDITORIAL_ACCOUNTS
from ...credentials import CredentialMode

STRUCTURED_OUTPUT_TOOL = "StructuredOutput"
EMPTY_MCP_CONFIG = '{"mcpServers":{}}'


def print_command(mode: CredentialMode | None) -> tuple[list[str], dict[str, str]]:
    account = EDITORIAL_ACCOUNTS[CLAUDE_PROVIDER]
    return (
        account.command(mode)
        + [
            "--print",
            "--verbose",
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--safe-mode",
            "--restricted",
            "--setting-sources",
            "",
            "--tools",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            EMPTY_MCP_CONFIG,
            "--no-session-persistence",
        ],
        account.credentials.environment(mode),
    )


def user_message(content: object, *, client_composed: bool = True) -> str:
    event: dict[str, object] = {
        "type": "user",
        "message": {"role": "user", "content": content},
        "parent_tool_use_id": None,
    }
    if client_composed:
        event["client_composed"] = True
    return json.dumps(event) + "\n"


def read_events(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as events:
        for line in events:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise TypeError("Invalid Claude Code event")
            yield event


def content_blocks(event: dict[str, Any]) -> Iterator[dict[str, Any]]:
    message = event.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), list):
        return
    for block in message["content"]:
        if isinstance(block, dict):
            yield block

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

KeyState = Literal["ready", "uninitialized", "locked", "mismatched", "unavailable"]
# Printable ASCII without spaces: every provider credential fits, and pasted whitespace is refused.
CREDENTIAL_TEXT = re.compile(r"[!-~]+\Z")
MAXIMUM_SECRET_LENGTH = 512
# Short values would give too much away through their last four characters.
LAST_FOUR_MINIMUM_LENGTH = 16


@dataclass(frozen=True)
class SecretField:
    name: str
    label: str
    secret: bool = True
    # An optional field may be saved empty, such as the key of a local model server.
    optional: bool = False


@dataclass(frozen=True)
class SecretGroup:
    """Credentials entered and checked together. Managed names are obtained by the backend, never pasted."""

    name: str
    label: str
    fields: tuple[SecretField, ...]
    managed: tuple[str, ...] = ()
    # Managed values that are not secret (model lists) and may be shown to the owner.
    public_managed: tuple[str, ...] = ()

    def stored_name(self, field_name: str) -> str:
        return f"{self.name}.{field_name}"

    def stored_names(self) -> list[str]:
        return [self.stored_name(name) for name in (*self.field_names(), *self.managed)]

    def field_names(self) -> list[str]:
        return [item.name for item in self.fields]


# The allow-list is code, not data: anything not named here is refused.
SECRET_GROUPS: dict[str, SecretGroup] = {
    group.name: group
    for group in (
        SecretGroup(
            "twitch",
            "Twitch",
            (
                SecretField("client_id", "Client ID", secret=False),
                SecretField("client_secret", "Client secret"),
            ),
            managed=("app_token",),
        ),
        SecretGroup(
            "anthropic",
            "Anthropic API",
            (SecretField("api_key", "API key"),),
            managed=("models",),
            public_managed=("models",),
        ),
        SecretGroup(
            "openai",
            "OpenAI API",
            (SecretField("api_key", "API key"),),
            managed=("models",),
            public_managed=("models",),
        ),
        SecretGroup(
            "openrouter",
            "OpenRouter",
            (SecretField("api_key", "API key"),),
            managed=("models",),
            public_managed=("models",),
        ),
        SecretGroup(
            "compatible",
            "OpenAI-compatible endpoint",
            (
                SecretField("base_url", "Base URL", secret=False),
                SecretField("api_key", "API key", optional=True),
            ),
            # Discovered models, and the ones that passed a sample-moment test and may be selected.
            managed=("models", "probed"),
            public_managed=("models", "probed"),
        ),
        # The OAuth client of the owner's own Google Cloud project, for uploads on their own quota.
        SecretGroup(
            "youtube",
            "Your Google project",
            (
                SecretField("client_id", "OAuth client ID", secret=False),
                SecretField("client_secret", "OAuth client secret"),
            ),
        ),
        # The owner's own TikTok developer app, with Login Kit for Desktop and the Content Posting API.
        SecretGroup(
            "tiktok",
            "Your TikTok app",
            (
                SecretField("client_key", "Client key", secret=False),
                SecretField("client_secret", "Client secret"),
            ),
        ),
        # The owner's own Meta app, with Facebook Login, for their Pages and linked Instagram accounts.
        SecretGroup(
            "meta",
            "Your Meta app",
            (
                SecretField("app_id", "App ID", secret=False),
                SecretField("app_secret", "App secret"),
            ),
        ),
    )
}


@dataclass(frozen=True)
class ManagedValue:
    value: str = field(repr=False)
    expires_at: datetime | None = None


@dataclass(frozen=True)
class CheckOutcome:
    """A passed check. Managed values (such as a fresh access token) are stored alongside the group."""

    message: str
    managed: dict[str, ManagedValue] = field(default_factory=dict)


class SecretRefused(ValueError):
    """A check failed. The message is safe to show the owner and never contains the value."""


class SecretsUnavailable(RuntimeError):
    def __init__(self, state: KeyState, message: str) -> None:
        super().__init__(message)
        self.state = state


SecretChecker = Callable[[dict[str, str]], CheckOutcome]


def validated_value(group: SecretGroup, field_name: str, value: str) -> str:
    spec = next(item for item in group.fields if item.name == field_name)
    label = spec.label
    clean = value.strip()
    if not clean and spec.optional:
        return ""
    if not clean:
        raise SecretRefused(f"{group.label} {label.lower()} is required")
    if len(clean) > MAXIMUM_SECRET_LENGTH or not CREDENTIAL_TEXT.fullmatch(clean):
        raise SecretRefused(
            f"{group.label} {label.lower()} has spaces or characters a key cannot have"
        )
    return clean

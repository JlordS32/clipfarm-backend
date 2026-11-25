from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from .contracts import MAXIMUM_SECRET_LENGTH, SecretsUnavailable
from .service import SecretService

MAXIMUM_FIELDS_PER_GROUP = 8


class SecretValues(BaseModel):
    # SecretStr keeps pasted values out of reprs, validation errors and tracebacks.
    model_config = ConfigDict(extra="forbid")
    values: dict[str, SecretStr] = Field(max_length=MAXIMUM_FIELDS_PER_GROUP)

    def plain(self) -> dict[str, str]:
        return {
            name: value.get_secret_value()[: MAXIMUM_SECRET_LENGTH + 1]
            for name, value in self.values.items()
        }


def register_secret_routes(
    app: FastAPI, service: SecretService, sanitize: Callable[[Any], Any]
) -> None:
    """Write-only credential routes. No response ever carries a secret value."""

    def guarded(action: Callable[[], Any]) -> Any:
        try:
            return sanitize(action())
        except SecretsUnavailable as error:
            raise ValueError(str(error)) from None

    @app.get("/v1/secrets")
    def list_secrets() -> Any:
        state, message = service.store.key_state()
        return sanitize(
            {"key_state": state, "key_message": message, "groups": service.store.summaries()}
        )

    @app.post("/v1/secrets/{group}")
    def save_secrets(group: str, body: SecretValues) -> Any:
        return guarded(lambda: service.save(group, body.plain()))

    @app.post("/v1/secrets/{group}/check")
    def check_secrets(group: str) -> Any:
        return guarded(lambda: service.recheck(group))

    @app.delete("/v1/secrets/{group}")
    def delete_secrets(group: str) -> Any:
        def remove() -> Any:
            service.delete(group)
            return service.summary(group)

        return guarded(remove)

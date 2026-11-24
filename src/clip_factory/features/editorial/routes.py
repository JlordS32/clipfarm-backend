from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI

from .accounts import EDITORIAL_ACCOUNTS


def register_editorial_provider_routes(
    app: FastAPI,
    account_statuses: Callable[[], dict[str, dict[str, Any]]],
    runtimes: dict[str, list[str]],
    publish_check: Callable[[str], None],
) -> None:
    def view(provider: str, states: dict[str, dict[str, Any]]) -> dict[str, Any]:
        account = EDITORIAL_ACCOUNTS.get(provider)
        if account is None:
            raise LookupError("Editorial provider not found")
        return {
            **asdict(account.status()),
            "runtimes": runtimes.get(provider, []),
            "admission": states.get(provider),
        }

    @app.get("/v1/editorial/providers")
    def editorial_providers() -> dict[str, Any]:
        states = account_statuses()
        return {"providers": [view(provider, states) for provider in EDITORIAL_ACCOUNTS]}

    @app.post("/v1/editorial/providers/{provider}/check")
    def check_editorial_provider(provider: str) -> dict[str, Any]:
        status = view(provider, account_statuses())
        publish_check(provider)
        return status

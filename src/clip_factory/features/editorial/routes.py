from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict

from .accounts import EDITORIAL_ACCOUNTS
from .credentials import CredentialMode
from .providers.codex.policy import CODEX_PROVIDER
from .providers.codex.usage import read_usage


class SwitchProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    credential_mode: CredentialMode


def register_editorial_provider_routes(
    app: FastAPI,
    account_statuses: Callable[[], dict[str, dict[str, Any]]],
    runtimes: dict[str, list[str]],
    publish_check: Callable[[str], None],
    switch_profile: Callable[[str, CredentialMode], None],
) -> None:
    def view(provider: str, states: dict[str, dict[str, Any]]) -> dict[str, Any]:
        account = EDITORIAL_ACCOUNTS.get(provider)
        if account is None:
            raise LookupError("Editorial provider not found")
        admission = states.get(provider)
        return {
            **asdict(account.status(admission.get("credential_mode") if admission else None)),
            "runtimes": runtimes.get(provider, []),
            "admission": admission,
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

    @app.post("/v1/editorial/providers/{provider}/profile")
    def switch_editorial_profile(provider: str, command: SwitchProfile) -> dict[str, Any]:
        account = EDITORIAL_ACCOUNTS.get(provider)
        if account is None:
            raise LookupError("Editorial provider not found")
        try:
            account.credentials.dedicated_directory(command.credential_mode)
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(409, "ClipFarm's dedicated credential folder is invalid") from None
        try:
            switch_profile(provider, command.credential_mode)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        return view(provider, account_statuses())

    @app.get("/v1/editorial/providers/codex/usage")
    def codex_usage(credential_mode: CredentialMode) -> dict[str, Any]:
        state = account_statuses().get(CODEX_PROVIDER)
        account = EDITORIAL_ACCOUNTS[CODEX_PROVIDER]
        mode = (state.get("credential_mode") if state else None) or account.credentials.mode
        if credential_mode != mode:
            raise HTTPException(409, "The selected Codex account changed. Reopen usage")
        status = account.status(credential_mode)
        windows = read_usage(credential_mode) if status.version_matches and status.signed_in else None
        return {"credential_mode": credential_mode, "windows": windows}

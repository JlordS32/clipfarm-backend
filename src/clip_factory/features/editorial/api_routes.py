from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from .api_usage import ApiUsageLedger
from .models import API_FAMILIES, MODEL_PATTERN

# A sanity ceiling, far above any real monthly editing volume.
MAXIMUM_MONTHLY_TOKENS = 10**12


class TokenLimit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    monthly_tokens: int | None = Field(default=None, ge=1, le=MAXIMUM_MONTHLY_TOKENS)


class ProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(pattern=MODEL_PATTERN)


def register_api_editor_routes(
    app: FastAPI,
    ledger: ApiUsageLedger,
    probe: Callable[[str], dict[str, Any]],
    sanitize: Callable[[Any], Any],
) -> None:
    """Spend per API provider this month, its limit, and the owner-triggered paid sample-moment test."""

    def usage() -> list[dict[str, Any]]:
        rows = ledger.this_month()
        result = []
        for family in API_FAMILIES.values():
            row = rows.get(family.provider) or {}
            result.append(
                {
                    "group": family.group,
                    "provider": family.provider,
                    "label": family.label,
                    "calls": row.get("calls") or 0,
                    "input_tokens": row.get("input_tokens") or 0,
                    "output_tokens": row.get("output_tokens") or 0,
                    "cost_usd": float(row["cost_usd"]) if row.get("cost_usd") is not None else None,
                    "monthly_token_limit": row.get("monthly_tokens"),
                }
            )
        return result

    @app.get("/v1/editorial/api-usage")
    def api_usage() -> Any:
        return sanitize({"providers": usage()})

    @app.post("/v1/editorial/api-usage/{group}/limit")
    def set_limit(group: str, body: TokenLimit) -> Any:
        family = API_FAMILIES.get(group)
        if family is None:
            raise LookupError("Unknown API provider")
        ledger.set_limit(family.provider, body.monthly_tokens)
        return sanitize({"providers": usage()})

    @app.post("/v1/editorial/probe")
    def run_probe(body: ProbeRequest) -> Any:
        return sanitize(probe(body.model))

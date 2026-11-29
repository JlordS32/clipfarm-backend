from collections.abc import Callable
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from .contracts import RuleInput
from .service import Automations


class ProfileAutomation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    enabled: bool


class RuleOrder(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    rule_ids: list[str] = Field(max_length=500)


def register_automation_routes(
    app: FastAPI,
    automations: Automations,
    default_model: Callable[[], str],
    sanitize: Callable[[Any], Any],
) -> None:
    store = automations.store

    @app.get("/v1/automations")
    def overview() -> Any:
        return sanitize(automations.overview())

    @app.post("/v1/automations/profiles/{profile_id}")
    def set_profile(profile_id: str, command: ProfileAutomation) -> Any:
        return sanitize(automations.set_profile(profile_id, command.enabled, default_model()))

    @app.post("/v1/automations/rules", status_code=201)
    def create_rule(rule: RuleInput) -> Any:
        return sanitize(store.create(rule))

    @app.post("/v1/automations/rules/order")
    def reorder(command: RuleOrder) -> Any:
        return sanitize(store.reorder(command.rule_ids))

    @app.post("/v1/automations/rules/{rule_id}")
    def update_rule(rule_id: str, rule: RuleInput) -> Any:
        return sanitize(store.update(rule_id, rule))

    @app.delete("/v1/automations/rules/{rule_id}")
    def delete_rule(rule_id: str) -> Any:
        store.delete(rule_id)
        return sanitize(automations.overview())

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from clip_factory.features.streamers import GateDecision, Observation

from .contracts import Actions, Conditions

Row = dict[str, Any]
SECONDS_PER_MINUTE = 60


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    folded = text.casefold()
    return any(word.casefold() in folded for word in words)


def matches(conditions: Conditions, provider: str, observation: Observation, now: datetime) -> bool:
    """Every condition that is set must hold. A fact the platform did not give (viewers, start time) fails the
    condition that needs it, so a rule never records on a guess."""
    if conditions.platforms and provider not in conditions.platforms:
        return False
    category = (observation.category or "").casefold()
    if conditions.categories_include and category not in {
        item.casefold() for item in conditions.categories_include
    }:
        return False
    if category and category in {item.casefold() for item in conditions.categories_exclude}:
        return False
    title = observation.title or ""
    if conditions.title_includes and not _has_any(title, conditions.title_includes):
        return False
    if conditions.title_excludes and _has_any(title, conditions.title_excludes):
        return False
    local = now.astimezone(ZoneInfo(conditions.timezone))
    if conditions.days and local.weekday() not in conditions.days:
        return False
    if conditions.start_hour is not None and conditions.end_hour is not None:
        start, end, hour = conditions.start_hour, conditions.end_hour, local.hour
        # A window that ends before it starts runs past midnight, such as 22 to 4.
        inside = start <= hour < end if start < end else hour >= start or hour < end
        if not inside:
            return False
    if conditions.min_viewers is not None and (
        observation.viewers is None or observation.viewers < conditions.min_viewers
    ):
        return False
    if conditions.min_minutes_live is not None:
        if observation.started_at is None:
            return False
        live_minutes = (now - observation.started_at).total_seconds() / SECONDS_PER_MINUTE
        if live_minutes < conditions.min_minutes_live:
            return False
    return True


def decide(
    rules: list[Row], provider: str, observation: Observation, now: datetime
) -> GateDecision:
    """The first enabled rule that matches decides; with none, the stream is only observed."""
    for rule in rules:
        if not rule["enabled"]:
            continue
        if not matches(Conditions.model_validate(rule["conditions"]), provider, observation, now):
            continue
        actions = Actions.model_validate(rule["actions"])
        return GateDecision(
            actions.record,
            "automation_rule" if actions.record else "rule_skips_recording",
            {
                "rule_id": rule["id"],
                "version": rule["version"],
                "name": rule["name"],
                "actions": actions.model_dump(mode="json"),
            },
        )
    return GateDecision(False, "no_rule_matched")

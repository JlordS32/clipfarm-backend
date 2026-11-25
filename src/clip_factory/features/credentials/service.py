import logging
from typing import Any

from clip_factory.infrastructure.logging import log_event

from .contracts import (
    SECRET_GROUPS,
    CheckOutcome,
    SecretChecker,
    SecretGroup,
    SecretRefused,
    SecretsUnavailable,
    validated_value,
)
from .store import SecretStore

logger = logging.getLogger(__name__)


class SecretService:
    """Checks credentials with their provider before they are stored. A failed check stores nothing."""

    def __init__(self, store: SecretStore, checkers: dict[str, SecretChecker]) -> None:
        self.store = store
        self.checkers = checkers

    def save(self, group_name: str, values: dict[str, str]) -> dict[str, Any]:
        group = self._group(group_name)
        unknown = set(values) - set(group.field_names())
        if unknown:
            raise SecretRefused(f"{group.label} does not take {', '.join(sorted(unknown))}")
        # Fields left out keep their stored value, so one credential can be replaced on its own.
        given = {name: validated_value(group, name, value) for name, value in values.items()}
        stored = self._stored(group) if set(given) != set(group.field_names()) else {}
        complete = {
            name: given[name] if name in given else stored.get(name, "")
            for name in group.field_names()
        }
        for name, value in complete.items():
            validated_value(group, name, value)
        outcome = self._check(group, complete)
        self.store.save(group, complete, outcome)
        log_event(
            logger, logging.INFO, "secrets.saved", group=group.name, fields=",".join(sorted(given))
        )
        return self.summary(group.name)

    def recheck(self, group_name: str) -> dict[str, Any]:
        group = self._group(group_name)
        values = self.store.read(group)
        if set(values) < set(group.field_names()):
            raise LookupError(f"{group.label} credentials are not saved")
        stored = {name: values[name] for name in group.field_names()}
        try:
            outcome = self._check(group, stored)
        except SecretRefused as error:
            self.store.record_check(group, None, str(error))
            raise
        for name, managed in outcome.managed.items():
            self.store.save_managed(group, name, managed)
        self.store.record_check(group, outcome)
        return self.summary(group.name)

    def delete(self, group_name: str) -> None:
        group = self._group(group_name)
        if not self.store.delete(group):
            raise LookupError(f"{group.label} credentials are not saved")
        log_event(logger, logging.INFO, "secrets.deleted", group=group.name)

    def summary(self, group_name: str) -> dict[str, Any]:
        return next(item for item in self.store.summaries() if item["group"] == group_name)

    def _stored(self, group: SecretGroup) -> dict[str, str]:
        try:
            return self.store.read(group)
        except SecretsUnavailable as error:
            if error.state == "uninitialized":
                return {}
            raise

    def _check(self, group: SecretGroup, values: dict[str, str]) -> CheckOutcome:
        checker = self.checkers.get(group.name)
        if checker is None:
            raise SecretRefused(f"{group.label} credentials cannot be checked on this install")
        try:
            return checker(values)
        except SecretRefused as error:
            log_event(
                logger, logging.WARNING, "secrets.refused", group=group.name, reason=str(error)
            )
            raise

    @staticmethod
    def _group(name: str) -> SecretGroup:
        group = SECRET_GROUPS.get(name)
        if group is None:
            raise LookupError("Unknown credential group")
        return group

from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.events import record_event
from clip_factory.features.streamers import GateDecision, Observation
from clip_factory.infrastructure.database import Database

from .contracts import RuleInput
from .evaluation import decide

Row = dict[str, Any]
# Rules for one profile come before rules for every profile; each group in the owner's order.
APPLICABLE_RULES = (
    "SELECT * FROM automation_rules WHERE profile_id IS NULL OR profile_id=%s "
    "ORDER BY profile_id IS NULL, position, created_at"
)


def capture_gate(
    connection: Connection[Row],
    profile_id: str,
    provider: str,
    observation: Observation,
    now: datetime,
) -> GateDecision | None:
    """The rules' decision for a live stream of an automated profile, or None when the profile is not automated
    and the watch keeps its own setting."""
    automated = connection.execute(
        "SELECT enabled FROM streamer_automation WHERE profile_id=%s", (profile_id,)
    ).fetchone()
    if automated is None or not automated["enabled"]:
        return None
    rules = connection.execute(APPLICABLE_RULES, (profile_id,)).fetchall()
    return decide(rules, provider, observation, now)


class AutomationStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    def rules(self) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT * FROM automation_rules ORDER BY profile_id IS NULL, profile_id, position, created_at"
            ).fetchall()

    def create(self, rule: RuleInput) -> Row:
        with self.db.connection() as connection:
            self._known_profile(connection, rule.profile_id)
            row = connection.execute(
                "INSERT INTO automation_rules(id,name,profile_id,position,enabled,conditions,actions) "
                "VALUES(%s,%s,%s,(SELECT COALESCE(max(position),0)+1 FROM automation_rules),%s,%s,%s) "
                "RETURNING *",
                (
                    str(uuid4()),
                    rule.name,
                    rule.profile_id,
                    rule.enabled,
                    Jsonb(rule.conditions.model_dump(mode="json")),
                    Jsonb(rule.actions.model_dump(mode="json")),
                ),
            ).fetchone()
            assert row is not None
            record_event(connection, None, "automation_rule_saved", {"rule_id": row["id"]})
            return row

    def update(self, rule_id: str, rule: RuleInput) -> Row:
        with self.db.connection() as connection:
            self._known_profile(connection, rule.profile_id)
            # Each change is a new version, so a recording can say exactly which rule started it.
            row = connection.execute(
                "UPDATE automation_rules SET name=%s,profile_id=%s,enabled=%s,conditions=%s,actions=%s,"
                "version=version+1,updated_at=now() WHERE id=%s RETURNING *",
                (
                    rule.name,
                    rule.profile_id,
                    rule.enabled,
                    Jsonb(rule.conditions.model_dump(mode="json")),
                    Jsonb(rule.actions.model_dump(mode="json")),
                    rule_id,
                ),
            ).fetchone()
            if row is None:
                raise LookupError("Rule not found")
            record_event(connection, None, "automation_rule_saved", {"rule_id": rule_id})
            return row

    def delete(self, rule_id: str) -> None:
        with self.db.connection() as connection:
            deleted = connection.execute(
                "DELETE FROM automation_rules WHERE id=%s RETURNING id", (rule_id,)
            ).fetchone()
            if deleted is None:
                raise LookupError("Rule not found")
            record_event(connection, None, "automation_rule_deleted", {"rule_id": rule_id})

    def reorder(self, rule_ids: list[str]) -> list[Row]:
        with self.db.connection() as connection:
            known = {
                row["id"]
                for row in connection.execute("SELECT id FROM automation_rules").fetchall()
            }
            if set(rule_ids) != known or len(rule_ids) != len(known):
                raise ValueError("Send every rule exactly once to reorder them")
            for position, rule_id in enumerate(rule_ids, start=1):
                connection.execute(
                    "UPDATE automation_rules SET position=%s WHERE id=%s", (position, rule_id)
                )
        return self.rules()

    def automated_profiles(self) -> dict[str, bool]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT profile_id,enabled FROM streamer_automation"
            ).fetchall()
        return {row["profile_id"]: row["enabled"] for row in rows}

    def set_profile(self, profile_id: str, enabled: bool) -> None:
        with self.db.connection() as connection:
            self._known_profile(connection, profile_id)
            connection.execute(
                "INSERT INTO streamer_automation(profile_id,enabled) VALUES(%s,%s) "
                "ON CONFLICT(profile_id) DO UPDATE SET enabled=EXCLUDED.enabled,updated_at=now()",
                (profile_id, enabled),
            )
            record_event(
                connection,
                None,
                "automation_profile_changed",
                {"profile_id": profile_id, "enabled": enabled},
            )

    @staticmethod
    def _known_profile(connection: Connection[Row], profile_id: str | None) -> None:
        if profile_id is None:
            return
        if (
            connection.execute(
                "SELECT 1 FROM streamer_profiles WHERE id=%s", (profile_id,)
            ).fetchone()
            is None
        ):
            raise LookupError("Streamer not found")

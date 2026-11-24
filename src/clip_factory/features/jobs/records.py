import re
from typing import Any

from psycopg import Connection

from clip_factory.features.events import record_event

__all__ = ["ADMISSION_LOCK", "ARTIFACT_PATTERN", "Row", "lock_admission", "record_event"]

Row = dict[str, Any]
ARTIFACT_PATTERN = re.compile(r"[0-9a-f]{64}")
ADMISSION_LOCK = 73120302


def lock_admission(connection: Connection[Row]) -> None:
    connection.execute("SELECT pg_advisory_xact_lock(%s)", (ADMISSION_LOCK,))


def register_accounts(connection: Connection[Row], providers: list[str]) -> None:
    connection.execute(
        "INSERT INTO account_state(provider) "
        "SELECT p.provider FROM unnest(%s::text[]) AS p(provider) "
        "WHERE NOT EXISTS (SELECT 1 FROM account_state WHERE provider=p.provider) "
        "ON CONFLICT(provider) DO NOTHING",
        (providers,),
    )

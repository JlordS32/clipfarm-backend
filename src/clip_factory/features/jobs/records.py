import re
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

Row = dict[str, Any]
ARTIFACT_PATTERN = re.compile(r"[0-9a-f]{64}")
ADMISSION_LOCK = 73120302


def event(
    connection: Connection[Row], run_id: str | None, kind: str, data: Row | None = None
) -> None:
    connection.execute(
        "INSERT INTO events(run_id,kind,data) VALUES(%s,%s,%s)", (run_id, kind, Jsonb(data or {}))
    )

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb


def record_event(
    connection: Connection[dict[str, Any]],
    run_id: str | None,
    kind: str,
    data: dict[str, Any] | None = None,
) -> None:
    connection.execute(
        "INSERT INTO events(run_id,kind,data) VALUES(%s,%s,%s)", (run_id, kind, Jsonb(data or {}))
    )

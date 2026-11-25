from dataclasses import dataclass
from typing import Any

from clip_factory.infrastructure.database import Database

PAGE_SIZE = 100
# Far more than any open tab could need to replay; older changes are pruned by `clipfarm cleanup`.
RETAINED_CHANGES = 50_000


@dataclass(frozen=True)
class Change:
    cursor: int
    payload: dict[str, Any]


class ChangeFeed:
    def __init__(self, database: Database) -> None:
        self.db = database

    def tail(self) -> int:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(max(cursor), 0) AS cursor FROM dashboard_changes"
            ).fetchone()
        assert row is not None
        return int(row["cursor"])

    def after(self, cursor: int) -> list[Change]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT cursor,payload FROM dashboard_changes WHERE cursor>%s "
                "ORDER BY cursor LIMIT %s",
                (cursor, PAGE_SIZE),
            ).fetchall()
        return [Change(row["cursor"], row["payload"]) for row in rows]

    def prune(self, keep: int = RETAINED_CHANGES, *, apply: bool) -> int:
        """Removes all but the newest `keep` changes, or counts them on a dry run."""
        statement = "FROM dashboard_changes WHERE cursor <= (SELECT max(cursor) FROM dashboard_changes) - %s"
        with self.db.connection() as connection:
            if not apply:
                row = connection.execute(
                    "SELECT count(*) AS count " + statement, (keep,)
                ).fetchone()
                assert row is not None
                return int(row["count"])
            return connection.execute("DELETE " + statement, (keep,)).rowcount

from collections.abc import Iterator
from contextlib import contextmanager
from importlib.resources import files
from typing import Any

from psycopg import Connection, Error
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

POOL_MIN_CONNECTIONS = 1
POOL_MAX_CONNECTIONS = 8
CONNECTION_TIMEOUT_SECONDS = 10
MIGRATION_LOCK_ID = 73120301

MIGRATIONS = tuple(
    resource.read_text(encoding="utf-8")
    for resource in sorted(
        files("clip_factory").joinpath("features", "jobs", "migrations").iterdir(),
        key=lambda item: item.name,
    )
    if resource.name.endswith(".sql")
)


class Database:
    def __init__(self, dsn: str) -> None:
        self._pool: ConnectionPool[Connection[dict[str, Any]]] = ConnectionPool(
            dsn,
            min_size=POOL_MIN_CONNECTIONS,
            max_size=POOL_MAX_CONNECTIONS,
            timeout=CONNECTION_TIMEOUT_SECONDS,
            kwargs={"row_factory": dict_row},
            open=False,
        )
        self._pool.open(wait=True)

    @contextmanager
    def connection(self) -> Iterator[Connection[dict[str, Any]]]:
        with self._pool.connection() as connection, connection.transaction():
            yield connection

    def migrate(self) -> None:
        with self.connection() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK_ID,))
            connection.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
            )
            for version, migration in enumerate(MIGRATIONS, start=1):
                if (
                    connection.execute(
                        "SELECT 1 FROM schema_migrations WHERE version=%s", (version,)
                    ).fetchone()
                    is None
                ):
                    connection.execute(migration)
                    connection.execute(
                        "INSERT INTO schema_migrations(version) VALUES(%s)", (version,)
                    )

    def ready(self) -> bool:
        try:
            with self.connection() as connection:
                version = connection.execute(
                    "SELECT count(*) AS applied,max(version) AS latest FROM schema_migrations"
                ).fetchone()
                return (
                    version is not None
                    and version["applied"] == len(MIGRATIONS)
                    and version["latest"] == len(MIGRATIONS)
                )
        except (Error, PoolTimeout):
            return False

    def close(self) -> None:
        self._pool.close()

import os
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from clip_factory.infrastructure.database import Database

TEST_DSN_ENV = "CLIPFARM_TEST_DATABASE_URL"

# Tests only ever read the dedicated test variable, never the service's CLIPFARM_DATABASE_URL.
requires_postgres = unittest.skipUnless(
    os.getenv(TEST_DSN_ENV), f"Requires a disposable PostgreSQL DSN in {TEST_DSN_ENV}"
)


class IsolatedSchema:
    """A throwaway schema in the test database, migrated on creation and dropped on close."""

    def __init__(self, prefix: str) -> None:
        # A lock timeout makes a locking regression fail instead of hanging the suite.
        lock_timeout = "5s"
        self.base_dsn = os.environ[TEST_DSN_ENV]
        self.schema = f"{prefix}_{uuid4().hex}"
        self.dsn = make_conninfo(
            self.base_dsn, options=f"-csearch_path={self.schema} -clock_timeout={lock_timeout}"
        )
        with psycopg.connect(self.base_dsn, autocommit=True) as connection:
            connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(self.schema)))
        self.db = Database(self.dsn)
        self.db.migrate()

    def close(self) -> None:
        self.db.close()
        with psycopg.connect(self.base_dsn, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.schema))
            )

import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from clip_factory.app.local_env import load_local_environment


def main() -> None:
    load_local_environment(Path.cwd())
    target = os.environ["CLIPFARM_DATABASE_URL"]
    name = str(conninfo_to_dict(target)["dbname"])
    with psycopg.connect(make_conninfo(target, dbname="postgres"), autocommit=True) as connection:
        if connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", (name,)).fetchone():
            return
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


if __name__ == "__main__":
    main()

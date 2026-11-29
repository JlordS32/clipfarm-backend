import logging
import os
import socket
import threading
from typing import Any, Literal, Self

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import log_event

Role = Literal["scanner", "worker", "publisher", "live", "recorder"]
ROLES: tuple[Role, ...] = ("scanner", "worker", "publisher", "live", "recorder")
HEARTBEAT_SECONDS = 10
# A process counts as online while its last beat is younger than this; rows older than the
# retention window belong to processes that stopped and are pruned.
ONLINE_SECONDS = 3 * HEARTBEAT_SECONDS
RETENTION_SECONDS = 24 * 60 * 60

Row = dict[str, Any]
logger = logging.getLogger(__name__)


class HeartbeatStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    def beat(self, instance_id: str, role: Role) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO process_heartbeats(instance_id,role,host,pid) VALUES(%s,%s,%s,%s) "
                "ON CONFLICT(instance_id) DO UPDATE SET last_seen_at=now()",
                (instance_id, role, socket.gethostname(), os.getpid()),
            )

    def stop(self, instance_id: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "DELETE FROM process_heartbeats WHERE instance_id=%s", (instance_id,)
            )

    def status(self) -> Row:
        with self.db.connection() as connection:
            connection.execute(
                "DELETE FROM process_heartbeats WHERE last_seen_at<now()-(%s*interval '1 second')",
                (RETENTION_SECONDS,),
            )
            rows = connection.execute(
                "SELECT role,host,pid,started_at,last_seen_at,"
                "last_seen_at>now()-(%s*interval '1 second') AS online "
                "FROM process_heartbeats ORDER BY role,started_at",
                (ONLINE_SECONDS,),
            ).fetchall()
        return {
            "processes": rows,
            **{
                f"{role}s_online": sum(row["online"] for row in rows if row["role"] == role)
                for role in ROLES
            },
        }


class Heartbeat:
    """Beats from a daemon thread, so long scans and stages never look like a dead process."""

    def __init__(self, store: HeartbeatStore, instance_id: str, role: Role) -> None:
        self.store = store
        self.instance_id = instance_id
        self.role = role
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"{role}-heartbeat", daemon=True)

    def __enter__(self) -> Self:
        self.store.beat(self.instance_id, self.role)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stopped.set()
        self._thread.join(timeout=HEARTBEAT_SECONDS)
        self.store.stop(self.instance_id)

    def _run(self) -> None:
        while not self._stopped.wait(HEARTBEAT_SECONDS):
            try:
                self.store.beat(self.instance_id, self.role)
            # A database hiccup skips one beat; the next one marks the process online again.
            except (DatabaseError, PoolTimeout) as error:
                log_event(
                    logger,
                    logging.WARNING,
                    "process.heartbeat.failed",
                    role=self.role,
                    reason=error,
                )

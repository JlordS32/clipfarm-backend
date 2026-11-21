from collections.abc import Callable
from typing import Any, Protocol

from psycopg import Connection

from .contracts import CaptureLeaseLost, session_key

Row = dict[str, Any]
LeaseFence = Callable[[Connection[Row], str, str], bool]


class SessionLedger(Protocol):
    """Session lifecycle reads/writes owned by the streamers feature, scoped to a caller's transaction."""

    def lock_retired(self, connection: Connection[Row], session_id: str) -> bool: ...

    def current_epoch(self, connection: Connection[Row], session_id: str) -> int | None: ...

    def mark_raw_cleaned(self, connection: Connection[Row], session_id: str) -> None: ...


def require_lease(
    fence: LeaseFence, connection: Connection[Row], session_id: str, lease_token: str
) -> None:
    session_key(session_id)
    if not fence(connection, session_id, lease_token):
        raise CaptureLeaseLost("Recorder lease is no longer active")

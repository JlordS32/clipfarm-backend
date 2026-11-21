from collections.abc import Iterator
from contextlib import contextmanager

from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database

from .live import LiveSignalState


class LiveSignalRepository:
    def __init__(self, database: Database) -> None:
        self.db = database

    def get(self, session_id: str) -> LiveSignalState | None:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT state FROM live_signal_state WHERE session_id=%s", (session_id,)
            ).fetchone()
        return LiveSignalState.model_validate(row["state"]) if row else None

    def get_many(self, session_ids: list[str]) -> dict[str, LiveSignalState]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT session_id,state FROM live_signal_state WHERE session_id=ANY(%s)",
                (session_ids,),
            ).fetchall()
        return {row["session_id"]: LiveSignalState.model_validate(row["state"]) for row in rows}

    @contextmanager
    def locked(self, session_id: str) -> Iterator[LiveSignalState | None]:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS acquired",
                ("live-signals:" + session_id,),
            ).fetchone()
            assert row is not None
            if not row["acquired"]:
                yield None
                return
            connection.execute(
                "INSERT INTO live_signal_state(session_id) VALUES(%s) ON CONFLICT DO NOTHING",
                (session_id,),
            )
            row = connection.execute(
                "SELECT state FROM live_signal_state WHERE session_id=%s FOR UPDATE", (session_id,)
            ).fetchone()
            assert row is not None
            state = LiveSignalState.model_validate(row["state"])
            yield state
            connection.execute(
                "UPDATE live_signal_state SET state=%s,updated_at=now() WHERE session_id=%s",
                (Jsonb(state.model_dump(mode="json")), session_id),
            )

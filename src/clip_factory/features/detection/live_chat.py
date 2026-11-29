from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from clip_factory.infrastructure.database import Database

from .audience import CHAT_HYPE, CHAT_NOISE, CHAT_PRODUCER

ChatAvailability = Literal["available", "unavailable", "unknown"]
CHATTER_WINDOW_SECONDS = 10
HYPE_WEIGHT = 2.0
Row = dict[str, Any]


@dataclass(frozen=True)
class LiveChatMessage:
    """One live chat message as received. Viewer text is untrusted: it is only filtered and counted here."""

    at: datetime
    author: str
    text: str


def whole_second(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(microsecond=0)


class ChatterWindow:
    """Distinct chatters in the trailing window, per wall-clock second, as replays count them: each chatter once per
    window, a reacting chatter twice, noise dropped. Seconds are closed in order; a message for a closed second is
    late and only counted as such."""

    def __init__(self, start: datetime, window_seconds: int = CHATTER_WINDOW_SECONDS) -> None:
        self.window = window_seconds
        self.through = whole_second(start)
        self.late = 0
        self._seconds: dict[datetime, dict[str, bool]] = {}

    def add(self, message: LiveChatMessage) -> None:
        if not message.author or CHAT_NOISE.search(message.text):
            return
        second = whole_second(message.at)
        if second < self.through:
            self.late += 1
            return
        authors = self._seconds.setdefault(second, {})
        authors[message.author] = authors.get(message.author, False) or bool(
            CHAT_HYPE.search(message.text)
        )

    def close(self, until: datetime) -> list[tuple[datetime, float]]:
        """Values for every second from the last close up to `until` (exclusive)."""
        until = whole_second(until)
        values = []
        second = self.through
        while second < until:
            window: dict[str, bool] = {}
            for offset in range(self.window):
                for author, hyped in self._seconds.get(
                    second - timedelta(seconds=offset), {}
                ).items():
                    window[author] = window.get(author, False) or hyped
            values.append((second, sum(HYPE_WEIGHT if hyped else 1.0 for hyped in window.values())))
            second += timedelta(seconds=1)
        self.through = max(self.through, until)
        horizon = self.through - timedelta(seconds=self.window)
        self._seconds = {key: value for key, value in self._seconds.items() if key >= horizon}
        return values


class LiveChatRepository:
    """Per-second chat activity of a recording session and whether its chat is being read."""

    def __init__(self, database: Database) -> None:
        self.db = database

    def set_state(
        self,
        session_id: str,
        availability: ChatAvailability,
        reason: str,
        source: str | None = None,
    ) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO live_chat_state(session_id,availability,reason,source,producer) "
                "VALUES(%s,%s,%s,%s,%s) ON CONFLICT(session_id) DO UPDATE SET "
                "availability=EXCLUDED.availability,reason=EXCLUDED.reason,"
                "source=COALESCE(EXCLUDED.source,live_chat_state.source),updated_at=now()",
                (session_id, availability, reason, source, CHAT_PRODUCER),
            )

    def record(
        self,
        session_id: str,
        values: Iterable[tuple[datetime, float]],
        through: datetime,
        late: int,
    ) -> None:
        rows = list(values)
        with self.db.connection() as connection:
            if rows:
                with connection.cursor() as cursor:
                    cursor.executemany(
                        "INSERT INTO live_chat_activity(session_id,at_second,chatters) VALUES(%s,%s,%s) "
                        "ON CONFLICT(session_id,at_second) DO UPDATE SET chatters=EXCLUDED.chatters",
                        [(session_id, second, value) for second, value in rows],
                    )
            connection.execute(
                "UPDATE live_chat_state SET observed_through=%s,late_messages=%s,updated_at=now() "
                "WHERE session_id=%s",
                (through, late, session_id),
            )

    def state(self, session_id: str) -> Row | None:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT * FROM live_chat_state WHERE session_id=%s", (session_id,)
            ).fetchone()

    def states(self, session_ids: list[str]) -> dict[str, Row]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM live_chat_state WHERE session_id=ANY(%s)", (session_ids,)
            ).fetchall()
        return {row["session_id"]: row for row in rows}

    def between(self, session_id: str, start: datetime, end: datetime) -> dict[datetime, float]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT at_second,chatters FROM live_chat_activity WHERE session_id=%s "
                "AND at_second>=%s AND at_second<%s",
                (session_id, start, end),
            ).fetchall()
        return {row["at_second"]: float(row["chatters"]) for row in rows}

    def prune(self, session_id: str, before: datetime) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "DELETE FROM live_chat_activity WHERE session_id=%s AND at_second<%s",
                (session_id, before),
            )

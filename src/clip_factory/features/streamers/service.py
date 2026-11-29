from __future__ import annotations

import re
from typing import Any

from clip_factory.infrastructure.database import Database

from . import leadership, sessions, watches
from .contracts import CaptureGate, Observation, ObserverPolicy, WatchConfig

Row = dict[str, Any]
DEFAULT_RETIRED_BATCH_SIZE = 100


class Streamers:
    def __init__(self, database: Database, policy: ObserverPolicy | None = None) -> None:
        self.db = database
        self.policy = policy or ObserverPolicy()

    def upsert_watch(self, config: WatchConfig) -> Row:
        return watches.upsert_watch(self.db, config, self.policy)

    def set_enabled(self, watch_id: str, enabled: bool, *, candidates_only: bool = False) -> bool:
        return watches.set_enabled(self.db, watch_id, enabled, candidates_only=candidates_only)

    def acquire_leadership(self, owner: str) -> str | None:
        return leadership.acquire_leadership(self.db, owner, self.policy.leadership_seconds)

    def renew_leadership(self, owner: str, token: str) -> bool:
        return leadership.renew_leadership(self.db, owner, token, self.policy.leadership_seconds)

    def release_leadership(self, owner: str, token: str) -> bool:
        return leadership.release_leadership(self.db, owner, token)

    def due_watches(self, owner: str, token: str) -> list[tuple[str, WatchConfig]]:
        return watches.due_watches(self.db, owner, token, self.policy.max_watches)

    def record_observation(
        self,
        watch_id: str,
        observation: Observation,
        owner: str,
        token: str,
        gate: CaptureGate | None = None,
    ) -> bool:
        return watches.record_observation(
            self.db, self.policy, watch_id, observation, owner, token, gate
        )

    def reconcile(self) -> list[Row]:
        return sessions.reconcile(self.db)

    def claim_session(self, node_id: str) -> Row | None:
        return sessions.claim_session(self.db, self.policy, node_id)

    def heartbeat_session(self, session_id: str, node_id: str, token: str) -> bool:
        return sessions.heartbeat_session(self.db, self.policy, session_id, node_id, token)

    def close_session(
        self, session_id: str, node_id: str, token: str, reason: str = "capture_ended"
    ) -> bool:
        return sessions.close_session(self.db, session_id, node_id, token, reason)

    def next_epoch(self, session_id: str, token: str) -> int | None:
        return sessions.next_epoch(self.db, session_id, token)

    def retired_sessions(self, node_id: str, limit: int = DEFAULT_RETIRED_BATCH_SIZE) -> list[str]:
        return sessions.retired_sessions(self.db, node_id, limit)

    def session_active(self, session_id: str, node_id: str, token: str) -> bool:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT node_id FROM capture_sessions WHERE id=%s", (session_id,)
            ).fetchone()
            return bool(
                row
                and row["node_id"] == node_id
                and leadership.validate_capture_lease(connection, session_id, token)
            )

    def list_watches(self) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT *,last_success_at IS NULL OR last_success_at<=clock_timestamp()-"
                "make_interval(secs=>(config->>'stale_after_seconds')::int) AS stale "
                "FROM watched_channels ORDER BY created_at,id"
            ).fetchall()

    def list_sessions(self, limit: int = 100) -> list[Row]:
        if not 1 <= limit <= 1000:
            raise ValueError("Session page must contain 1-1000 entries")
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT s.*,w.config,w.candidate_enabled FROM capture_sessions s "
                "JOIN watched_channels w ON w.id=s.watch_id ORDER BY s.created_at DESC,s.id LIMIT %s",
                (limit,),
            ).fetchall()

    def get_session(self, session_id: str) -> Row | None:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT s.*,w.config,w.candidate_enabled FROM capture_sessions s "
                "JOIN watched_channels w ON w.id=s.watch_id WHERE s.id=%s",
                (session_id,),
            ).fetchone()

    def local_sessions(self, node_id: str) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT s.*,w.config,w.candidate_enabled FROM capture_sessions s "
                "JOIN watched_channels w ON w.id=s.watch_id WHERE s.node_id=%s "
                "AND s.state IN ('recording','draining') AND s.lease_until>clock_timestamp() "
                "ORDER BY s.created_at,s.id",
                (node_id,),
            ).fetchall()

    def get_watch(self, watch_id: str) -> Row | None:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT *,last_success_at IS NULL OR last_success_at<=clock_timestamp()-"
                "make_interval(secs=>(config->>'stale_after_seconds')::int) AS stale "
                "FROM watched_channels WHERE id=%s",
                (watch_id,),
            ).fetchone()

    def record_session_status(self, session_id: str, token: str, reason: str) -> bool:
        if re.fullmatch(r"[a-z0-9_]{1,100}", reason) is None:
            raise ValueError("Session status requires a bounded public reason code")
        with self.db.connection() as connection:
            if not leadership.validate_capture_lease(connection, session_id, token):
                return False
            connection.execute(
                "UPDATE capture_sessions SET reason=%s,updated_at=clock_timestamp() WHERE id=%s",
                (reason, session_id),
            )
            return True

    def leadership_status(self) -> Row:
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT owner_id,updated_at,lease_until,"
                "COALESCE(lease_until>clock_timestamp(),false) AS active FROM observer_leadership WHERE id=1"
            ).fetchone()
            assert row is not None
            return row

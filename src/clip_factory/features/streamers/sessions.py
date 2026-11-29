from __future__ import annotations

from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database

from .contracts import ObserverPolicy, WatchConfig
from .leadership import STREAMERS_LOCK, validate_capture_lease

Row = dict[str, Any]


def reconcile(database: Database) -> list[Row]:
    with database.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (STREAMERS_LOCK,))
        watches = connection.execute(
            "SELECT *,clock_timestamp() AS checked_at FROM watched_channels FOR UPDATE"
        ).fetchall()
        for watch in watches:
            config = WatchConfig.model_validate(watch["config"])
            last_success = watch["last_success_at"]
            fresh = (
                last_success is not None
                and (watch["checked_at"] - last_success).total_seconds()
                < config.stale_after_seconds
            )
            intent = watch["capture_intent"] and watch["enabled"] and fresh
            if not intent and watch["capture_intent"]:
                connection.execute(
                    "UPDATE watched_channels SET capture_intent=false,intent_reason=%s WHERE id=%s",
                    ("provider_stale" if not fresh else "capture_disabled", watch["id"]),
                )
            sessions = connection.execute(
                "SELECT * FROM capture_sessions WHERE watch_id=%s AND state!='ended' FOR UPDATE",
                (watch["id"],),
            ).fetchall()
            for session in sessions:
                if not intent or session["broadcast_id"] != watch["broadcast_id"]:
                    state = "ended" if session["state"] == "pending" else "draining"
                    connection.execute(
                        "UPDATE capture_sessions SET state=%s,reason=%s,updated_at=clock_timestamp(),"
                        "ended_at=CASE WHEN %s='ended' THEN clock_timestamp() ELSE ended_at END WHERE id=%s",
                        (state, "capture_policy_stop", state, session["id"]),
                    )
            if intent and watch["broadcast_id"] and watch["original_url"]:
                connection.execute(
                    "INSERT INTO capture_sessions(id,watch_id,provider,broadcast_id,original_url,creator,model,"
                    "automation) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(provider,broadcast_id) DO NOTHING",
                    (
                        str(uuid4()),
                        watch["id"],
                        watch["provider"],
                        watch["broadcast_id"],
                        watch["original_url"],
                        config.creator,
                        config.model,
                        Jsonb(watch["automation"]) if watch["automation"] is not None else None,
                    ),
                )
                connection.execute(
                    "UPDATE watched_channels SET intent_reason='broadcast_owned_by_alias' "
                    "WHERE id=%s AND EXISTS(SELECT 1 FROM capture_sessions WHERE provider=%s "
                    "AND broadcast_id=%s AND watch_id!=%s)",
                    (watch["id"], watch["provider"], watch["broadcast_id"], watch["id"]),
                )
                connection.execute(
                    "UPDATE capture_sessions SET state='pending',reason='eligible_after_policy_stop',"
                    "ended_at=NULL,lease_until=NULL,lease_token=NULL,node_id=NULL,"
                    "updated_at=clock_timestamp() WHERE watch_id=%s AND broadcast_id=%s "
                    "AND state='ended' AND reason IN ('capture_policy_stop','drain_lease_expired')",
                    (watch["id"], watch["broadcast_id"]),
                )
        connection.execute(
            "UPDATE capture_sessions SET state='ended',reason='drain_lease_expired',"
            "ended_at=clock_timestamp(),updated_at=clock_timestamp() WHERE state='draining' "
            "AND (lease_until IS NULL OR lease_until<=clock_timestamp())"
        )
        return connection.execute(
            "SELECT * FROM capture_sessions ORDER BY created_at,id"
        ).fetchall()


def claim_session(database: Database, policy: ObserverPolicy, node_id: str) -> Row | None:
    if not node_id or len(node_id) > 200:
        raise ValueError("Bounded recorder node identity required")
    with database.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (STREAMERS_LOCK,))
        counts = connection.execute(
            "SELECT count(*) AS total,count(*) FILTER(WHERE node_id=%s) AS node "
            "FROM capture_sessions WHERE state IN ('recording','draining') "
            "AND lease_until>clock_timestamp()",
            (node_id,),
        ).fetchone()
        assert counts is not None
        if counts["total"] >= policy.recorder_capacity or counts["node"] >= policy.node_capacity:
            return None
        session = connection.execute(
            "SELECT s.*,w.config FROM capture_sessions s JOIN watched_channels w ON w.id=s.watch_id "
            "WHERE (s.state='pending' OR (s.state='recording' AND s.lease_until<=clock_timestamp())) "
            "AND w.enabled AND w.capture_intent AND w.broadcast_id=s.broadcast_id "
            "AND w.last_success_at>clock_timestamp()-make_interval(secs=>(w.config->>'stale_after_seconds')::int) "
            "AND NOT EXISTS(SELECT 1 FROM capture_sessions other WHERE other.watch_id=s.watch_id "
            "AND other.id!=s.id AND other.state IN ('recording','draining') "
            "AND other.lease_until>clock_timestamp()) "
            "ORDER BY s.created_at,s.id FOR UPDATE OF s SKIP LOCKED LIMIT 1"
        ).fetchone()
        if session is None:
            return None
        token = str(uuid4())
        result = connection.execute(
            "UPDATE capture_sessions SET state='recording',reason='recorder_assigned',node_id=%s,"
            "lease_token=%s,lease_until=clock_timestamp()+make_interval(secs=>%s),epoch=epoch+1,"
            "updated_at=clock_timestamp() WHERE id=%s RETURNING *",
            (node_id, token, policy.recorder_lease_seconds, session["id"]),
        ).fetchone()
        assert result is not None
        result["config"] = session["config"]
        return result


def heartbeat_session(
    database: Database, policy: ObserverPolicy, session_id: str, node_id: str, token: str
) -> bool:
    with database.connection() as connection:
        return (
            connection.execute(
                "UPDATE capture_sessions SET lease_until=clock_timestamp()+make_interval(secs=>%s),"
                "updated_at=clock_timestamp() WHERE id=%s AND node_id=%s AND lease_token=%s "
                "AND lease_until>clock_timestamp() AND state IN ('recording','draining') RETURNING id",
                (policy.recorder_lease_seconds, session_id, node_id, token),
            ).fetchone()
            is not None
        )


def close_session(
    database: Database, session_id: str, node_id: str, token: str, reason: str
) -> bool:
    if not reason or len(reason) > 100:
        raise ValueError("Bounded session reason required")
    with database.connection() as connection:
        return (
            connection.execute(
                "UPDATE capture_sessions SET state='ended',reason=%s,ended_at=clock_timestamp(),"
                "updated_at=clock_timestamp(),lease_until=NULL WHERE id=%s AND node_id=%s "
                "AND lease_token=%s AND lease_until>clock_timestamp() "
                "AND state IN ('recording','draining') RETURNING id",
                (reason, session_id, node_id, token),
            ).fetchone()
            is not None
        )


def next_epoch(database: Database, session_id: str, token: str) -> int | None:
    with database.connection() as connection:
        if not validate_capture_lease(connection, session_id, token):
            return None
        row = connection.execute(
            "UPDATE capture_sessions SET epoch=epoch+1,updated_at=clock_timestamp() "
            "WHERE id=%s RETURNING epoch",
            (session_id,),
        ).fetchone()
        assert row is not None
        return int(row["epoch"])


def retired_sessions(database: Database, node_id: str, limit: int) -> list[str]:
    maximum_batch_size = 1000
    if not node_id or not 1 <= limit <= maximum_batch_size:
        raise ValueError("Retired cleanup requires a node and bounded batch size")
    with database.connection() as connection:
        rows = connection.execute(
            "SELECT id FROM capture_sessions WHERE node_id=%s AND state='ended' "
            "AND raw_cleanup_at IS NULL AND (lease_until IS NULL OR lease_until<=clock_timestamp()) "
            "ORDER BY ended_at NULLS FIRST,created_at,id LIMIT %s",
            (node_id, limit),
        ).fetchall()
    return [row["id"] for row in rows]

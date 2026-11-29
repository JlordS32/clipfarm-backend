from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb

from clip_factory.infrastructure.database import Database

from .channels import lock_profiles
from .contracts import CaptureGate, Observation, ObserverPolicy, WatchConfig
from .leadership import STREAMERS_LOCK, require_leadership
from .profiles import ensure_profile

Row = dict[str, Any]


def upsert_watch(database: Database, config: WatchConfig, policy: ObserverPolicy) -> Row:
    config = WatchConfig.model_validate(config.model_dump())
    with database.connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (STREAMERS_LOCK,))
        lock_profiles(connection)
        existing = connection.execute(
            "SELECT id FROM watched_channels WHERE provider=%s AND channel_id=%s",
            (config.provider, config.channel_id),
        ).fetchone()
        count = connection.execute("SELECT count(*) AS count FROM watched_channels").fetchone()
        assert count is not None
        if existing is None and count["count"] >= policy.max_watches:
            raise ValueError("Configured watch capacity is exhausted")
        profile_id = ensure_profile(
            connection, name=config.creator, provider=config.provider, channel_id=config.channel_id
        )
        row = connection.execute(
            "INSERT INTO watched_channels(id,provider,channel_id,config,enabled,candidate_enabled,profile_id) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(provider,channel_id) DO UPDATE "
            "SET config=EXCLUDED.config,enabled=EXCLUDED.enabled,"
            "candidate_enabled=EXCLUDED.candidate_enabled,next_check_at=clock_timestamp(),"
            "profile_id=EXCLUDED.profile_id,updated_at=clock_timestamp() RETURNING *",
            (
                str(uuid4()),
                config.provider,
                config.channel_id,
                Jsonb(config.model_dump(mode="json")),
                config.enabled,
                config.candidate_enabled,
                profile_id,
            ),
        ).fetchone()
        assert row is not None
        return row


def set_enabled(database: Database, watch_id: str, enabled: bool, *, candidates_only: bool) -> bool:
    with database.connection() as connection:
        field = "candidate_enabled" if candidates_only else "enabled"
        # The selected identifier is a fixed program value, never user input.
        row = connection.execute(
            f"UPDATE watched_channels SET {field}=%s,config=jsonb_set(config,ARRAY[%s],%s),"
            "next_check_at=clock_timestamp(),updated_at=clock_timestamp() WHERE id=%s RETURNING id",
            (enabled, field, Jsonb(enabled), watch_id),
        ).fetchone()
        if row and not enabled and not candidates_only:
            connection.execute(
                "UPDATE watched_channels SET capture_intent=false,intent_reason='capture_disabled' "
                "WHERE id=%s",
                (watch_id,),
            )
        return row is not None


def due_watches(
    database: Database, owner: str, token: str, limit: int
) -> list[tuple[str, WatchConfig]]:
    with database.connection() as connection:
        require_leadership(connection, owner, token)
        rows = connection.execute(
            "SELECT id,config FROM watched_channels WHERE enabled AND next_check_at<=clock_timestamp() "
            "ORDER BY next_check_at,id LIMIT %s",
            (limit,),
        ).fetchall()
        return [(row["id"], WatchConfig.model_validate(row["config"])) for row in rows]


def _intent(
    row: Row,
    config: WatchConfig,
    observation: Observation,
    now: datetime,
    eligible: bool,
    ineligible_reason: str,
) -> tuple[bool, str]:
    if not config.enabled:
        return False, "capture_disabled"
    if observation.state == "unknown":
        last_success = row["last_success_at"]
        fresh = (
            last_success is not None
            and (now - last_success).total_seconds() < config.stale_after_seconds
        )
        return bool(
            row["capture_intent"] and fresh
        ), "provider_unknown_grace" if fresh else "provider_stale"
    if eligible:
        return True, "eligible_live"
    transition = row["transition_since"] or now
    grace = (now - transition).total_seconds() < config.transition_grace_seconds
    confirmations = (
        observation.state == "offline" and row["offline_count"] < config.offline_confirmations
    )
    if row["capture_intent"] and (grace or confirmations):
        return True, "transition_grace"
    return False, "confirmed_offline" if observation.state == "offline" else ineligible_reason


def record_observation(
    database: Database,
    policy: ObserverPolicy,
    watch_id: str,
    observation: Observation,
    owner: str,
    token: str,
    gate: CaptureGate | None = None,
) -> bool:
    observation = Observation.model_validate(observation.model_dump())
    with database.connection() as connection:
        require_leadership(connection, owner, token)
        row = connection.execute(
            "SELECT *,clock_timestamp() AS checked_at FROM watched_channels WHERE id=%s FOR UPDATE",
            (watch_id,),
        ).fetchone()
        if row is None or not row["enabled"]:
            return False
        config = WatchConfig.model_validate(row["config"])
        if observation.original_url and ("youtube.com" in observation.original_url) != (
            config.provider == "youtube"
        ):
            raise ValueError("Observation belongs to another provider")
        now = row["checked_at"]
        eligible = observation.state == "live" and (
            not config.allowed_categories or observation.category in config.allowed_categories
        )
        ineligible_reason = "category_ineligible"
        # An automated profile's rules replace the watch's own category list.
        decision = (
            gate(connection, row["profile_id"], config.provider, observation, now)
            if gate is not None and row["profile_id"] is not None and observation.state == "live"
            else None
        )
        if decision is not None:
            eligible = decision.record
            ineligible_reason = decision.reason
        # Grace after a stream ends keeps the rule that started the recording.
        if observation.state != "live":
            automation = row["automation"]
        elif decision is not None and decision.record:
            automation = decision.rule
        else:
            automation = None
        offline_count = row["offline_count"] + 1 if observation.state == "offline" else 0
        if eligible:
            transition_since = None
        elif observation.state == "unknown":
            transition_since = row["transition_since"]
        else:
            transition_since = row["transition_since"] or now
        row.update(offline_count=offline_count, transition_since=transition_since)
        intent, reason = _intent(row, config, observation, now, eligible, ineligible_reason)
        failures = row["failures"] + 1 if observation.state == "unknown" else 0
        delay = (
            min(
                config.online_poll_seconds * (2 ** min(failures, 10)),
                policy.maximum_backoff_seconds,
            )
            if failures
            else config.online_poll_seconds
        )
        connection.execute(
            "UPDATE watched_channels SET observed_state=%s,observation=%s,observed_at=%s,"
            "last_success_at=CASE WHEN %s THEN last_success_at ELSE %s END,"
            "next_check_at=%s+make_interval(secs=>%s),failures=%s,transition_since=%s,offline_count=%s,"
            "capture_intent=%s,intent_reason=%s,broadcast_id=COALESCE(%s,broadcast_id),"
            "original_url=COALESCE(%s,original_url),automation=%s,updated_at=%s WHERE id=%s",
            (
                observation.state,
                Jsonb(observation.model_dump(mode="json")),
                now,
                observation.state == "unknown",
                now,
                now,
                delay,
                failures,
                transition_since,
                offline_count,
                intent,
                reason,
                observation.broadcast_id if eligible else None,
                observation.original_url if eligible else None,
                Jsonb(automation) if automation is not None else None,
                now,
                watch_id,
            ),
        )
        return True

from datetime import datetime
from typing import Any
from uuid import uuid4

from psycopg import Connection, errors
from psycopg.types.json import Jsonb

from clip_factory.features.events import record_event
from clip_factory.infrastructure.database import Database

from .contracts import ACTIVE_STATES, ChannelDefaults, ConnectedChannel

Row = dict[str, Any]

_CHANNEL_COLUMNS = (
    "c.id,c.provider,c.channel_id,c.title,c.avatar_url,c.client_mode,c.client_key,c.state,"
    "c.paused_until,c.pause_reason,c.defaults,c.connected_at,c.checked_at,c.sign_in_expires_at,"
    "c.auto_publish_since"
)
# What a disconnected channel keeps: no name, picture or YouTube ID, as YouTube's policies require once the
# owner revokes access. Its uploads stay listed under this name.
DISCONNECTED_TITLE = "Disconnected channel"
_PUBLICATION_COLUMNS = (
    "p.id,p.run_id,p.revision_id,p.artifact_id,p.channel_id,p.metadata,p.state,p.attempts,"
    "p.available_at,p.size_bytes,p.bytes_sent,p.final_chunk_sent,p.video_id,p.applied_privacy,"
    "p.private_locked,p.error_code,p.error_message,p.upload_started_at,p.processing_since,"
    "p.published_at,p.scheduled_for,p.public_url,p.created_at,p.updated_at"
)


class LeaseLost(RuntimeError):
    """Another publisher took this publication over after our lease ran out."""


class PublishingStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    # Sign-in attempts

    def create_attempt(
        self,
        state_digest: str,
        client_mode: str,
        redirect_uri: str,
        expires_at: datetime,
        provider: str = "youtube",
    ) -> tuple[int, list[int]]:
        """A new attempt, and the IDs of old ones removed, whose leftover verifiers can be deleted."""
        with self.db.connection() as connection:
            purged = connection.execute(
                "DELETE FROM publishing_attempts WHERE expires_at < now() - interval '1 day' "
                "RETURNING id"
            ).fetchall()
            row = connection.execute(
                "INSERT INTO publishing_attempts(provider,state_digest,client_mode,redirect_uri,expires_at) "
                "VALUES(%s,%s,%s,%s,%s) RETURNING id",
                (provider, state_digest, client_mode, redirect_uri, expires_at),
            ).fetchone()
        assert row is not None
        return int(row["id"]), [int(item["id"]) for item in purged]

    def take_attempt(self, state_digest: str) -> Row | None:
        """Use an attempt once. An expired, used or unknown state returns nothing."""
        with self.db.connection() as connection:
            return connection.execute(
                "UPDATE publishing_attempts SET used_at=now() WHERE state_digest=%s "
                "AND used_at IS NULL AND expires_at > now() RETURNING *",
                (state_digest,),
            ).fetchone()

    # Channels

    def save_channel(self, channel: ConnectedChannel, client_mode: str, client_key: str) -> Row:
        with self.db.connection() as connection:
            row = connection.execute(
                "INSERT INTO publishing_channels(provider,channel_id,title,avatar_url,client_mode,client_key,"
                "sign_in_expires_at,checked_at) VALUES(%s,%s,%s,%s,%s,%s,%s,now()) "
                "ON CONFLICT(provider,channel_id) DO UPDATE SET title=EXCLUDED.title,"
                "avatar_url=EXCLUDED.avatar_url,client_mode=EXCLUDED.client_mode,"
                "client_key=EXCLUDED.client_key,sign_in_expires_at=EXCLUDED.sign_in_expires_at,"
                "state='connected',paused_until=NULL,pause_reason=NULL,"
                "connected_at=now(),checked_at=now(),updated_at=now() RETURNING id",
                (
                    channel.provider,
                    channel.channel_id,
                    channel.title,
                    channel.avatar_url,
                    client_mode,
                    client_key,
                    channel.sign_in_expires_at,
                ),
            ).fetchone()
            assert row is not None
            record_event(connection, None, "channel_connected", {"channel_id": row["id"]})
        found = self.channel(int(row["id"]))
        assert found is not None
        return found

    def channels(self, day_start: datetime) -> list[Row]:
        """Every channel ever connected, with uploads started in the current quota day."""
        with self.db.connection() as connection:
            rows = connection.execute(
                f"SELECT {_CHANNEL_COLUMNS},"
                "(SELECT count(*) FROM publications p WHERE p.channel_id=c.id "
                "AND p.upload_started_at >= %(day)s) AS uploads_today,"
                "(SELECT count(*) FROM publications p WHERE p.channel_id=c.id "
                "AND p.upload_started_at > now()-interval '24 hours') AS uploads_last_24h,"
                "(SELECT count(*) FROM publications p JOIN publishing_channels pc ON pc.id=p.channel_id "
                "WHERE pc.client_key=c.client_key AND p.upload_started_at >= %(day)s) AS project_uploads_today,"
                "COALESCE((SELECT array_agg(r.profile_id ORDER BY r.profile_id) FROM publishing_routes r "
                "WHERE r.channel_id=c.id), '{}') AS profile_ids "
                "FROM publishing_channels c ORDER BY c.state='disconnected', c.title, c.id",
                {"day": day_start},
            ).fetchall()
        return rows

    def channel(self, channel_id: int) -> Row | None:
        with self.db.connection() as connection:
            return connection.execute(
                f"SELECT {_CHANNEL_COLUMNS} FROM publishing_channels c WHERE c.id=%s", (channel_id,)
            ).fetchone()

    def update_channel(
        self,
        channel_id: int,
        defaults: ChannelDefaults | None,
        profile_ids: list[str] | None,
        auto_publish: bool | None = None,
    ) -> None:
        with self.db.connection() as connection:
            found = connection.execute(
                "SELECT id FROM publishing_channels WHERE id=%s AND state<>'disconnected' FOR UPDATE",
                (channel_id,),
            ).fetchone()
            if found is None:
                raise LookupError("Channel not found")
            if defaults is not None:
                connection.execute(
                    "UPDATE publishing_channels SET defaults=%s,updated_at=now() WHERE id=%s",
                    (Jsonb(defaults.model_dump(mode="json")), channel_id),
                )
            if auto_publish is not None:
                # Turning it on starts from now, so clips approved earlier are never published unasked.
                connection.execute(
                    "UPDATE publishing_channels SET auto_publish_since=CASE WHEN %s "
                    "THEN COALESCE(auto_publish_since,now()) END,updated_at=now() WHERE id=%s",
                    (auto_publish, channel_id),
                )
            if profile_ids is not None:
                known = connection.execute(
                    "SELECT count(*) AS known FROM streamer_profiles WHERE id = ANY(%s)",
                    (profile_ids,),
                ).fetchone()
                if known is None or known["known"] != len(set(profile_ids)):
                    raise LookupError("Streamer not found")
                connection.execute(
                    "DELETE FROM publishing_routes WHERE channel_id=%s AND NOT profile_id = ANY(%s)",
                    (channel_id, profile_ids),
                )
                # A streamer routes to one channel, so choosing it here moves it from any other.
                for profile_id in profile_ids:
                    connection.execute(
                        "INSERT INTO publishing_routes(profile_id,channel_id) VALUES(%s,%s) "
                        "ON CONFLICT(profile_id) DO UPDATE SET channel_id=EXCLUDED.channel_id",
                        (profile_id, channel_id),
                    )

    def set_channel_state(self, channel_id: int, state: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publishing_channels SET state=%s,updated_at=now() WHERE id=%s",
                (state, channel_id),
            )
            if state == "reconnect_required":
                record_event(
                    connection, None, "channel_reconnect_required", {"channel_id": channel_id}
                )

    def disconnect(self, channel_id: int) -> None:
        """Forget the channel's platform data at once, cancel uploads that have not started, and hand ones in
        flight to the owner, since nothing can finish them without the channel."""
        with self.db.connection() as connection:
            # Reconnecting the same channel later makes a new record.
            connection.execute(
                "UPDATE publishing_channels SET state='disconnected',title=%s,avatar_url=NULL,"
                "channel_id='removed-' || id,sign_in_expires_at=NULL,paused_until=NULL,"
                "pause_reason=NULL,updated_at=now() WHERE id=%s",
                (DISCONNECTED_TITLE, channel_id),
            )
            connection.execute("DELETE FROM publishing_routes WHERE channel_id=%s", (channel_id,))
            connection.execute(
                "UPDATE publications SET state='cancelled',updated_at=now() "
                "WHERE channel_id=%s AND state='queued' AND upload_started_at IS NULL",
                (channel_id,),
            )
            connection.execute(
                "UPDATE publications SET state='unconfirmed',lease_token=NULL,lease_until=NULL,"
                "error_code='channel_disconnected',"
                "error_message='The channel was disconnected before this upload finished',"
                "updated_at=now() WHERE channel_id=%s AND state IN ('queued','uploading','processing')",
                (channel_id,),
            )
            record_event(connection, None, "channel_disconnected", {"channel_id": channel_id})

    def pause_channel(self, channel_id: int, until: datetime, reason: str) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publishing_channels SET paused_until=%s,pause_reason=%s,updated_at=now() WHERE id=%s",
                (until, reason, channel_id),
            )
            record_event(
                connection,
                None,
                "publishing_quota_reached",
                {"resets_at": until.isoformat(), "channel_id": channel_id, "reason": reason},
            )

    def pause_project(self, client_key: str, until: datetime, reason: str) -> None:
        """A Google project's daily quota is shared, so every channel spending it pauses together."""
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publishing_channels SET paused_until=%s,pause_reason=%s,updated_at=now() "
                "WHERE client_key=%s",
                (until, reason, client_key),
            )
            record_event(
                connection, None, "publishing_quota_reached", {"resets_at": until.isoformat()}
            )

    def routed_channel(self, profile_id: str | None) -> int | None:
        if profile_id is None:
            return None
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT r.channel_id FROM publishing_routes r JOIN publishing_channels c "
                "ON c.id=r.channel_id WHERE r.profile_id=%s AND c.state<>'disconnected'",
                (profile_id,),
            ).fetchone()
        return int(row["channel_id"]) if row else None

    # Publications

    def publish_source(self, run_id: str) -> Row | None:
        """A clip with its approved revision and provenance, or None when it has no live clip."""
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT r.id AS run_id,r.profile_id,r.approved_revision_id,"
                "r.source_metadata->'credit'->>'creator' AS creator,"
                "r.source_metadata->'credit'->>'original_url' AS original_url,"
                "c.id AS revision_id,c.artifact_id,c.decision->>'title' AS title,"
                "c.decision->>'caption' AS caption,"
                "COALESCE(c.decision->'tags','[]') AS tags,"
                "COALESCE(c.decision->'hashtags','[]') AS hashtags,"
                "p.name AS streamer "
                "FROM runs r LEFT JOIN clip_revisions c ON c.id=r.approved_revision_id "
                "LEFT JOIN streamer_profiles p ON p.id=r.profile_id "
                "WHERE r.id=%s AND r.deleted_at IS NULL AND r.clip_deleted_at IS NULL "
                "AND r.clip_archived_at IS NULL",
                (run_id,),
            ).fetchone()

    def other_channels(self, revision_id: int, channel_id: int) -> list[int]:
        """Other channels on the same platform that already have this revision. Posting one clip to YouTube and
        TikTok is ordinary; several channels of one platform is what reused-content rules are about."""
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT DISTINCT p.channel_id FROM publications p "
                "JOIN publishing_channels c ON c.id=p.channel_id "
                "JOIN publishing_channels target ON target.id=%s "
                "WHERE p.revision_id=%s AND p.channel_id<>target.id AND p.state<>'cancelled' "
                "AND c.provider=target.provider",
                (channel_id, revision_id),
            ).fetchall()
        return [int(row["channel_id"]) for row in rows]

    def queue(
        self,
        *,
        source: Row,
        channel_id: int,
        idempotency_key: str,
        metadata: dict[str, Any],
        scheduled_for: datetime | None = None,
    ) -> Row:
        with self.db.connection() as connection:
            existing = self._by_key(connection, idempotency_key)
            if existing is not None and existing["state"] == "cancelled":
                raise ValueError("That upload was cancelled. Publish the clip again to send it")
            if existing is not None:
                return existing
            try:
                with connection.transaction():
                    row = connection.execute(
                        "INSERT INTO publications(run_id,revision_id,artifact_id,channel_id,"
                        "idempotency_key,metadata,scheduled_for,available_at) "
                        "VALUES(%s,%s,%s,%s,%s,%s,%s,COALESCE(%s,now())) RETURNING id",
                        (
                            source["run_id"],
                            source["revision_id"],
                            source["artifact_id"],
                            channel_id,
                            idempotency_key,
                            Jsonb(metadata),
                            scheduled_for,
                            scheduled_for,
                        ),
                    ).fetchone()
            except errors.UniqueViolation:
                raise ValueError(
                    "This clip is already published or queued for that channel"
                ) from None
            assert row is not None
            record_event(
                connection,
                source["run_id"],
                "publication_queued",
                {"publication_id": row["id"], "channel_id": channel_id},
            )
            found = self._by_key(connection, idempotency_key)
        assert found is not None
        return found

    def automatic_candidates(self, limit: int) -> list[Row]:
        """Clips approved since their streamer's channel turned auto-publish on, not yet sent anywhere."""
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT r.id AS run_id,r.approved_revision_id AS revision_id,c.id AS channel_id "
                "FROM runs r JOIN publishing_routes pr ON pr.profile_id=r.profile_id "
                "JOIN publishing_channels c ON c.id=pr.channel_id "
                "WHERE c.state='connected' AND c.auto_publish_since IS NOT NULL "
                "AND r.approved_revision_id IS NOT NULL AND r.deleted_at IS NULL AND r.clip_deleted_at IS NULL "
                "AND r.clip_archived_at IS NULL "
                "AND EXISTS (SELECT 1 FROM reviews v WHERE v.run_id=r.id AND v.revision_id=r.approved_revision_id "
                "AND v.action='approve' AND v.created_at>=c.auto_publish_since) "
                # Anything already sent, cancelled by the owner or sent elsewhere is left alone.
                "AND NOT EXISTS (SELECT 1 FROM publications p WHERE p.revision_id=r.approved_revision_id) "
                "ORDER BY r.updated_at LIMIT %s",
                (limit,),
            ).fetchall()

    def publications_for_run(self, run_id: str) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                f"SELECT {_PUBLICATION_COLUMNS},c.title AS channel_title,c.avatar_url AS channel_avatar_url,"
                "c.provider AS channel_provider "
                "FROM publications p JOIN publishing_channels c ON c.id=p.channel_id "
                "WHERE p.run_id=%s ORDER BY p.id DESC",
                (run_id,),
            ).fetchall()

    def all_publications(
        self,
        states: list[str] | None,
        provider: str | None,
        channel_id: int | None,
        limit: int,
        before_id: int | None,
    ) -> list[Row]:
        """Every upload across clips, newest first, with its clip and channel, for the Publishing page."""
        with self.db.connection() as connection:
            return connection.execute(
                f"SELECT {_PUBLICATION_COLUMNS},c.title AS channel_title,c.avatar_url AS channel_avatar_url,"
                "c.provider AS channel_provider,cr.decision->>'title' AS clip_title "
                "FROM publications p JOIN publishing_channels c ON c.id=p.channel_id "
                "JOIN clip_revisions cr ON cr.id=p.revision_id "
                "WHERE (%(states)s::text[] IS NULL OR p.state = ANY(%(states)s)) "
                "AND (%(provider)s::text IS NULL OR c.provider=%(provider)s) "
                "AND (%(channel)s::bigint IS NULL OR p.channel_id=%(channel)s) "
                "AND (%(before)s::bigint IS NULL OR p.id < %(before)s) "
                "ORDER BY p.id DESC LIMIT %(limit)s",
                {
                    "states": states,
                    "provider": provider,
                    "channel": channel_id,
                    "before": before_id,
                    "limit": limit,
                },
            ).fetchall()

    def publication_counts(self) -> dict[str, int]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT state,count(*) AS total FROM publications GROUP BY state"
            ).fetchall()
        return {row["state"]: int(row["total"]) for row in rows}

    def unconfirmed(self, limit: int) -> list[Row]:
        """Uploads waiting for the owner to say whether a video was made, newest first."""
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT p.id,p.run_id,p.metadata->>'title' AS title,c.title AS channel_title,"
                "c.provider AS channel_provider "
                "FROM publications p JOIN publishing_channels c ON c.id=p.channel_id "
                "WHERE p.state='unconfirmed' ORDER BY p.updated_at DESC LIMIT %s",
                (limit,),
            ).fetchall()

    def publication(self, publication_id: int) -> Row | None:
        with self.db.connection() as connection:
            return connection.execute(
                f"SELECT {_PUBLICATION_COLUMNS} FROM publications p WHERE p.id=%s",
                (publication_id,),
            ).fetchone()

    def claim(
        self,
        worker_id: str,
        lease_seconds: float,
        day_start: datetime,
        daily_caps: dict[str, int],
        channel_caps: dict[str, int] | None = None,
    ) -> Row | None:
        """The next publication a publisher may work on. A new upload waits while its quota key's posts for the
        day reach its platform's cap, or while its channel's uploads in the last 24 hours reach the platform's
        per-channel cap (YouTube's own limit on each channel)."""
        token = uuid4().hex
        with self.db.connection() as connection:
            row = connection.execute(
                f"SELECT {_PUBLICATION_COLUMNS} FROM publications p "
                "JOIN publishing_channels c ON c.id=p.channel_id "
                "WHERE p.state = ANY(%(active)s) AND p.available_at <= now() "
                "AND (p.lease_until IS NULL OR p.lease_until < now()) "
                "AND c.state='connected' AND (c.paused_until IS NULL OR c.paused_until <= now()) "
                "AND (p.upload_started_at IS NOT NULL OR (SELECT count(*) FROM publications q "
                "JOIN publishing_channels qc ON qc.id=q.channel_id WHERE qc.client_key=c.client_key "
                "AND q.upload_started_at >= %(day)s) < (%(caps)s::jsonb->>c.provider)::int) "
                "AND (p.upload_started_at IS NOT NULL OR %(channel_caps)s::jsonb->>c.provider IS NULL "
                "OR (SELECT count(*) FROM publications r WHERE r.channel_id=c.id "
                "AND r.upload_started_at > now()-interval '24 hours') "
                "< (%(channel_caps)s::jsonb->>c.provider)::int) "
                "ORDER BY p.available_at,p.id LIMIT 1 FOR UPDATE OF p SKIP LOCKED",
                {
                    "active": list(ACTIVE_STATES),
                    "day": day_start,
                    "caps": Jsonb(daily_caps),
                    "channel_caps": Jsonb(channel_caps or {}),
                },
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "UPDATE publications SET lease_token=%s,lease_until=now()+(%s*interval '1 second'),"
                "worker_id=%s,updated_at=now() WHERE id=%s",
                (token, lease_seconds, worker_id, row["id"]),
            )
        row["lease_token"] = token
        return row

    def update(self, claim: Row, **fields: Any) -> None:
        """Change a claimed publication, only while this publisher still holds its lease."""
        assignments = ",".join(f"{name}=%({name})s" for name in fields)
        values = {
            name: Jsonb(value) if isinstance(value, dict) else value
            for name, value in fields.items()
        }
        with self.db.connection() as connection:
            updated = connection.execute(
                f"UPDATE publications SET {assignments},updated_at=now() "
                "WHERE id=%(id)s AND lease_token=%(token)s",
                {**values, "id": claim["id"], "token": claim["lease_token"]},
            ).rowcount
        if not updated:
            raise LeaseLost(f"Publication {claim['id']} was taken over")

    def extend(self, claim: Row, lease_seconds: float) -> None:
        with self.db.connection() as connection:
            updated = connection.execute(
                "UPDATE publications SET lease_until=now()+(%s*interval '1 second') "
                "WHERE id=%s AND lease_token=%s",
                (lease_seconds, claim["id"], claim["lease_token"]),
            ).rowcount
        if not updated:
            raise LeaseLost(f"Publication {claim['id']} was taken over")

    def release(self, claim: Row, available_at: datetime, **fields: Any) -> None:
        self.update(claim, available_at=available_at, lease_token=None, lease_until=None, **fields)

    def settle(self, claim: Row, state: str, event: str, **fields: Any) -> None:
        """End a publication's work in one state and tell the dashboard."""
        self.update(claim, state=state, lease_token=None, lease_until=None, **fields)
        with self.db.connection() as connection:
            record_event(
                connection,
                claim["run_id"],
                event,
                {"publication_id": claim["id"], "channel_id": claim["channel_id"]},
            )

    def owner_action(self, publication_id: int, allowed: tuple[str, ...], **fields: Any) -> Row:
        """An owner's retry, cancel or confirmation, refused when the publication moved on meanwhile."""
        assignments = ",".join(f"{name}=%({name})s" for name in fields)
        with self.db.connection() as connection:
            row = connection.execute(
                "SELECT state,lease_until > now() AS leased FROM publications WHERE id=%s FOR UPDATE",
                (publication_id,),
            ).fetchone()
            if row is None:
                raise LookupError("Publication not found")
            if row["state"] not in allowed or row["leased"]:
                raise ValueError("This upload has already moved on")
            connection.execute(
                f"UPDATE publications SET {assignments},lease_token=NULL,lease_until=NULL,"
                "updated_at=now() WHERE id=%(id)s",
                {**fields, "id": publication_id},
            )
        found = self.publication(publication_id)
        assert found is not None
        return found

    @staticmethod
    def _by_key(connection: Connection[Row], key: str) -> Row | None:
        return connection.execute(
            f"SELECT {_PUBLICATION_COLUMNS} FROM publications p WHERE p.idempotency_key=%s", (key,)
        ).fetchone()

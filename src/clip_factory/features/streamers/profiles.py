from __future__ import annotations

from base64 import b64decode
from binascii import Error as InvalidBase64
from typing import Any
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.events import record_event
from clip_factory.features.providers import ChannelIdentity, channel_page_url, normalized_channel
from clip_factory.features.providers.page_image import page_image
from clip_factory.infrastructure.database import Database

from .channels import (
    lock_profiles,
    matching_channels,
    profile_channels,
    save_channel,
    sync_channel_watches,
)

Row = dict[str, Any]
MAXIMUM_NAME_LENGTH = 200
MAXIMUM_NOTES_LENGTH = 2000
MAXIMUM_AVATAR_LENGTH = 32768
DEFAULT_PAGE_SIZE = 50
AVATAR_PREFIX = "data:image/webp;base64,"
PROFILE_SUMMARIES = """
    SELECT p.id,p.name,p.notes,p.created_at,p.updated_at,
           first_channel.provider,first_channel.channel_id,first_channel.handle,
           COALESCE(p.avatar_override,(SELECT avatar_url FROM streamer_channels
               WHERE profile_id=p.id AND avatar_url IS NOT NULL ORDER BY created_at,id LIMIT 1))
               AS avatar_url,
           p.avatar_override IS NOT NULL AS has_custom_avatar,
           (SELECT count(*) FROM streamer_channels WHERE profile_id=p.id) AS channel_count,
           (SELECT count(*) FROM recording_scans WHERE profile_id=p.id AND deleted_at IS NULL)
               AS recording_count,
           (SELECT count(*) FROM runs WHERE profile_id=p.id AND deleted_at IS NULL
               AND clip_deleted_at IS NULL AND clip_archived_at IS NULL
               AND current_revision_id IS NOT NULL) AS clip_count,
           (SELECT count(*) FROM watched_channels WHERE profile_id=p.id) AS watch_count
    FROM streamer_profiles p
    LEFT JOIN LATERAL (SELECT provider,channel_id,handle FROM streamer_channels
        WHERE profile_id=p.id ORDER BY created_at,id LIMIT 1) first_channel ON true
"""


class ChannelAlreadyLinked(ValueError):
    pass


def profile_name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def ensure_profile(
    connection: Connection[Row],
    *,
    name: str,
    provider: str | None = None,
    channel_id: str | None = None,
    identity: ChannelIdentity | None = None,
) -> str | None:
    display = name.strip()[:MAXIMUM_NAME_LENGTH].rstrip()
    if not display:
        return None
    key = profile_name_key(display)
    if identity is None and provider and channel_id:
        identity = normalized_channel(provider, channel_id)
    lock_profiles(connection)
    matches = matching_channels(connection, identity) if identity else []
    if identity and matches:
        profile_id = matches[0]["profile_id"]
        if profile_id is None:
            return None
        save_channel(connection, identity, str(profile_id), matches)
        return str(profile_id)
    existing = connection.execute(
        "SELECT p.id,EXISTS (SELECT 1 FROM streamer_channels WHERE profile_id=p.id) AS linked "
        "FROM streamer_profiles p WHERE p.name_key IN (%s,lower(regexp_replace(%s,'\\s+',' ','g'))) "
        "AND (%s OR NOT EXISTS (SELECT 1 FROM streamer_channels WHERE profile_id=p.id)) "
        "ORDER BY linked,created_at,id LIMIT 2",
        (key, display, identity is None),
    ).fetchall()
    if len(existing) == 1 or (existing and not existing[0]["linked"]):
        profile_id = str(existing[0]["id"])
    else:
        profile_id = str(uuid4())
        connection.execute(
            "INSERT INTO streamer_profiles(id,name,name_key) VALUES(%s,%s,%s)",
            (profile_id, display, key),
        )
    if identity:
        save_channel(connection, identity, profile_id, [])
    return profile_id


def channel_needs_avatar(database: Database, identity: ChannelIdentity) -> bool:
    with database.connection() as connection:
        matches = matching_channels(connection, identity)
    return not matches or bool(matches[0]["profile_id"] and not matches[0]["avatar_url"])


def bind_run_profile(connection: Connection[Row], metadata: Row) -> tuple[Row, str | None]:
    origin = metadata.get("origin")
    scan_id = origin.get("scan_id") if isinstance(origin, dict) else None
    if isinstance(scan_id, str):
        scan = connection.execute(
            "SELECT profile_id FROM recording_scans WHERE id=%s", (scan_id,)
        ).fetchone()
        return _profile_metadata(metadata, scan["profile_id"] if scan else None)
    capture = metadata.get("capture_context")
    session_id = capture.get("session_id") if isinstance(capture, dict) else None
    if isinstance(session_id, str):
        watch = connection.execute(
            "SELECT w.profile_id FROM capture_sessions s JOIN watched_channels w ON w.id=s.watch_id "
            "WHERE s.id=%s",
            (session_id,),
        ).fetchone()
        if watch is not None:
            return _profile_metadata(metadata, watch["profile_id"])
    credit = metadata.get("credit")
    creator = credit.get("creator") if isinstance(credit, dict) else None
    if not isinstance(creator, str) or not creator.strip():
        return _profile_metadata(metadata, None)
    channel = metadata.get("source_channel")
    identity = None
    if isinstance(channel, dict):
        provider, channel_id, handle = (
            channel.get("provider"),
            channel.get("channel_id"),
            channel.get("handle"),
        )
        if isinstance(provider, str) and isinstance(channel_id, str):
            identity = normalized_channel(
                provider, channel_id, handle if isinstance(handle, str) else None
            )
    return _profile_metadata(metadata, ensure_profile(connection, name=creator, identity=identity))


def _profile_metadata(metadata: Row, profile_id: str | None) -> tuple[Row, str | None]:
    if profile_id is not None:
        return {**metadata, "profile_id": profile_id}, profile_id
    return {key: value for key, value in metadata.items() if key != "profile_id"}, None


def _validated_avatar(avatar: str | None) -> str | None:
    if avatar is None:
        return None
    if not avatar.startswith(AVATAR_PREFIX) or len(avatar) > MAXIMUM_AVATAR_LENGTH:
        raise ValueError("Upload a small WebP image")
    try:
        decoded = b64decode(avatar[len(AVATAR_PREFIX) :], validate=True)
    except InvalidBase64:
        raise ValueError("Upload a valid WebP image") from None
    if not decoded.startswith(b"RIFF") or decoded[8:12] != b"WEBP":
        raise ValueError("Upload a valid WebP image")
    return avatar


class StreamerProfiles:
    def __init__(self, database: Database) -> None:
        self.db = database

    def list_profiles(self) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(PROFILE_SUMMARIES + " ORDER BY p.name,p.id").fetchall()

    @staticmethod
    def _summary(connection: Connection[Row], profile_id: str) -> Row:
        profile = connection.execute(PROFILE_SUMMARIES + " WHERE p.id=%s", (profile_id,)).fetchone()
        if profile is None:
            raise LookupError("Streamer not found")
        return profile

    def get(self, profile_id: str) -> Row:
        with self.db.connection() as connection:
            profile = self._summary(connection, profile_id)
            profile["channels"] = profile_channels(connection, profile_id)
            profile["watches"] = connection.execute(
                "SELECT id,provider,channel_id,enabled,candidate_enabled FROM watched_channels "
                "WHERE profile_id=%s ORDER BY created_at,id",
                (profile_id,),
            ).fetchall()
            profile["recordings"] = connection.execute(
                "SELECT id,url,name,creator,state,created_at FROM recording_scans "
                "WHERE profile_id=%s AND deleted_at IS NULL ORDER BY created_at DESC,id DESC "
                "LIMIT %s",
                (profile_id, DEFAULT_PAGE_SIZE),
            ).fetchall()
            for channel in profile["channels"]:
                if channel["provider"] != "twitch" or channel["avatar_url"]:
                    continue
                image = page_image(
                    channel_page_url(ChannelIdentity("twitch", channel["channel_id"]))
                )
                if not image:
                    continue
                connection.execute(
                    "UPDATE streamer_channels SET avatar_url=%s WHERE id=%s AND avatar_url IS NULL",
                    (image, channel["id"]),
                )
                channel["avatar_url"] = image
                if not profile["avatar_url"]:
                    profile["avatar_url"] = image
                break
        return profile

    def update(self, profile_id: str, *, name: str | None, notes: str | None) -> Row:
        if name is None and notes is None:
            raise ValueError("A name or notes change is required")
        with self.db.connection() as connection:
            current = connection.execute(
                "SELECT name,notes FROM streamer_profiles WHERE id=%s FOR UPDATE", (profile_id,)
            ).fetchone()
            if current is None:
                raise LookupError("Streamer not found")
            display = current["name"] if name is None else name.strip()
            if not display or len(display) > MAXIMUM_NAME_LENGTH:
                raise ValueError("Streamer name must be 1-200 characters")
            stored_notes = current["notes"] if notes is None else (notes.strip() or None)
            if stored_notes is not None and len(stored_notes) > MAXIMUM_NOTES_LENGTH:
                raise ValueError("Streamer notes must be at most 2000 characters")
            connection.execute(
                "UPDATE streamer_profiles SET name=%s,notes=%s,updated_at=now() WHERE id=%s",
                (display, stored_notes, profile_id),
            )
            record_event(connection, None, "streamer_updated", {"profile_id": profile_id})
            return self._summary(connection, profile_id)

    def set_avatar(self, profile_id: str, avatar: str | None) -> Row:
        avatar = _validated_avatar(avatar)
        with self.db.connection() as connection:
            updated = connection.execute(
                "UPDATE streamer_profiles SET avatar_override=%s,updated_at=now() WHERE id=%s",
                (avatar, profile_id),
            )
            if not updated.rowcount:
                raise LookupError("Streamer not found")
            record_event(connection, None, "streamer_updated", {"profile_id": profile_id})
            return self._summary(connection, profile_id)

    def create(self, identity: ChannelIdentity, name: str | None = None) -> Row:
        """A new streamer from one channel, named as the owner typed or else after the channel."""
        display = (name or identity.name or identity.handle or identity.channel_id).strip()
        display = display[:MAXIMUM_NAME_LENGTH].rstrip()
        with self.db.connection() as connection:
            lock_profiles(connection)
            matches = matching_channels(connection, identity)
            owner = next((row["profile_id"] for row in matches if row["profile_id"]), None)
            if owner is not None:
                existing = self._summary(connection, owner)
                raise ChannelAlreadyLinked(f"This channel already belongs to {existing['name']}")
            profile_id = str(uuid4())
            connection.execute(
                "INSERT INTO streamer_profiles(id,name,name_key) VALUES(%s,%s,%s)",
                (profile_id, display, profile_name_key(display)),
            )
            channel_id = save_channel(connection, identity, profile_id, matches)
            channel = connection.execute(
                "SELECT * FROM streamer_channels WHERE id=%s", (channel_id,)
            ).fetchone()
            assert channel is not None
            sync_channel_watches(connection, channel, profile_id)
            record_event(connection, None, "streamer_created", {"profile_id": profile_id})
            return self._summary(connection, profile_id)

    def link_channel(
        self, profile_id: str, identity: ChannelIdentity, replace_id: str | None = None
    ) -> Row:
        with self.db.connection() as connection:
            lock_profiles(connection)
            self._summary(connection, profile_id)
            matches = matching_channels(connection, identity)
            if any(row["profile_id"] not in (None, profile_id) for row in matches):
                raise ChannelAlreadyLinked(
                    "This channel belongs to another profile. Merge the profiles or unlink it there first"
                )
            if (
                replace_id is not None
                and not connection.execute(
                    "SELECT 1 FROM streamer_channels WHERE profile_id=%s AND id=%s",
                    (profile_id, replace_id),
                ).fetchone()
            ):
                raise LookupError("Linked channel not found")
            channel_id = save_channel(connection, identity, profile_id, matches)
            if (
                replace_id is not None
                and replace_id != channel_id
                and connection.execute(
                    "SELECT 1 FROM streamer_channels WHERE profile_id=%s AND id=%s",
                    (profile_id, replace_id),
                ).fetchone()
            ):
                self._unlink_channel(connection, profile_id, replace_id)
            channel = connection.execute(
                "SELECT * FROM streamer_channels WHERE id=%s", (channel_id,)
            ).fetchone()
            assert channel is not None
            sync_channel_watches(connection, channel, profile_id)
            self._channel_changed(connection, profile_id)
            return self._summary(connection, profile_id)

    def unlink_channel(self, profile_id: str, channel_id: str) -> Row:
        with self.db.connection() as connection:
            lock_profiles(connection)
            self._unlink_channel(connection, profile_id, channel_id)
            self._channel_changed(connection, profile_id)
            return self._summary(connection, profile_id)

    @staticmethod
    def _unlink_channel(connection: Connection[Row], profile_id: str, channel_id: str) -> None:
        channel = connection.execute(
            "UPDATE streamer_channels SET profile_id=NULL "
            "WHERE profile_id=%s AND id=%s RETURNING *",
            (
                profile_id,
                channel_id,
            ),
        ).fetchone()
        if channel is None:
            raise LookupError("Linked channel not found")
        sync_channel_watches(connection, channel, None)

    @staticmethod
    def _channel_changed(connection: Connection[Row], profile_id: str) -> None:
        connection.execute(
            "UPDATE streamer_profiles SET updated_at=now() WHERE id=%s", (profile_id,)
        )
        record_event(connection, None, "streamer_updated", {"profile_id": profile_id})

    def merge(self, source_id: str, target_id: str) -> Row:
        if source_id == target_id:
            raise ValueError("Choose two different streamers to merge")
        with self.db.connection() as connection:
            lock_profiles(connection)
            profiles = connection.execute(
                "SELECT id FROM streamer_profiles WHERE id=ANY(%s) ORDER BY id FOR UPDATE",
                ([source_id, target_id],),
            ).fetchall()
            if len(profiles) != 2:
                raise LookupError("Streamer not found")
            connection.execute(
                "UPDATE streamer_channels SET profile_id=%s WHERE profile_id=%s",
                (target_id, source_id),
            )
            connection.execute(
                "UPDATE watched_channels SET profile_id=%s,updated_at=now() WHERE profile_id=%s",
                (target_id, source_id),
            )
            connection.execute(
                "UPDATE recording_scans SET profile_id=%s,updated_at=now() WHERE profile_id=%s",
                (target_id, source_id),
            )
            connection.execute(
                "UPDATE automation_rules SET profile_id=%s,updated_at=now() WHERE profile_id=%s",
                (target_id, source_id),
            )
            connection.execute(
                "INSERT INTO streamer_automation(profile_id,enabled) SELECT %s,enabled "
                "FROM streamer_automation WHERE profile_id=%s "
                "ON CONFLICT(profile_id) DO UPDATE "
                "SET enabled=streamer_automation.enabled OR EXCLUDED.enabled,updated_at=now()",
                (target_id, source_id),
            )
            connection.execute(
                "UPDATE runs SET profile_id=%s,source_metadata=source_metadata||%s,"
                "updated_at=now() WHERE profile_id=%s",
                (target_id, Jsonb({"profile_id": target_id}), source_id),
            )
            connection.execute(
                "UPDATE streamer_profiles target SET notes=COALESCE(target.notes,source.notes),"
                "avatar_override=COALESCE(target.avatar_override,source.avatar_override),"
                "updated_at=now() FROM streamer_profiles source WHERE target.id=%s AND source.id=%s",
                (target_id, source_id),
            )
            connection.execute("DELETE FROM streamer_profiles WHERE id=%s", (source_id,))
            record_event(
                connection,
                None,
                "streamer_merged",
                {"source_id": source_id, "profile_id": target_id},
            )
            return self._summary(connection, target_id)

    def attach_scan(self, scan_id: str, profile_id: str | None) -> Row:
        with self.db.connection() as connection:
            lock_profiles(connection)
            if profile_id is not None:
                self._summary(connection, profile_id)
            scan = connection.execute(
                "UPDATE recording_scans SET profile_id=%s,profile_assigned=true,updated_at=now() "
                "WHERE id=%s AND deleted_at IS NULL RETURNING *",
                (profile_id, scan_id),
            ).fetchone()
            if scan is None:
                raise LookupError("Scan not found")
            connection.execute(
                "UPDATE runs SET profile_id=%s,source_metadata=(source_metadata-'profile_id')||%s,"
                "updated_at=now() WHERE deleted_at IS NULL AND "
                "(source_metadata->'origin'->>'scan_id'=%s OR "
                "(source_metadata->'origin'->>'scan_id' IS NULL AND id IN "
                "(SELECT run_id FROM scan_candidates WHERE scan_id=%s AND run_id IS NOT NULL)))",
                (
                    profile_id,
                    Jsonb({"profile_id": profile_id} if profile_id else {}),
                    scan_id,
                    scan_id,
                ),
            )
            record_event(
                connection, None, "streamer_updated", {"profile_id": profile_id, "scan_id": scan_id}
            )
        return scan

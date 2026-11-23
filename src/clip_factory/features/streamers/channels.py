from dataclasses import replace
from typing import Any
from uuid import uuid4

from psycopg import Connection

from clip_factory.features.providers import ChannelIdentity, channel_page_url

Row = dict[str, Any]
PROFILES_LOCK = 73120352


def lock_profiles(connection: Connection[Row]) -> None:
    connection.execute("SELECT pg_advisory_xact_lock(%s)", (PROFILES_LOCK,))


def matching_channels(connection: Connection[Row], identity: ChannelIdentity) -> list[Row]:
    return connection.execute(
        "SELECT * FROM streamer_channels WHERE provider=%s "
        "AND (channel_id=%s OR handle=%s OR channel_id=%s) "
        "ORDER BY (channel_id=%s) DESC, created_at,id",
        (
            identity.provider,
            identity.channel_id,
            identity.channel_id,
            identity.handle,
            identity.channel_id,
        ),
    ).fetchall()


def save_channel(
    connection: Connection[Row], identity: ChannelIdentity, profile_id: str, matches: list[Row]
) -> str:
    existing = matches[0] if matches else None
    if (
        identity.handle is not None
        and connection.execute(
            "SELECT 1 FROM streamer_channels WHERE provider=%s AND handle=%s AND channel_id<>%s",
            (identity.provider, identity.handle, identity.channel_id),
        ).fetchone()
    ):
        # The provider can recycle handles. Separate stable IDs retain their own history.
        identity = replace(identity, handle=None)
    if existing and existing["channel_id"] != identity.channel_id:
        if identity.channel_id.startswith("@"):
            identity = replace(identity, channel_id=str(existing["channel_id"]))
    elif existing:
        for alias in matches[1:]:
            if alias["profile_id"] == profile_id and alias["channel_id"] == identity.handle:
                connection.execute("DELETE FROM streamer_channels WHERE id=%s", (alias["id"],))
            elif identity.handle in (alias["channel_id"], alias["handle"]):
                identity = replace(identity, handle=None)
    if existing is None:
        channel_id = str(uuid4())
        connection.execute(
            "INSERT INTO streamer_channels(id,profile_id,provider,channel_id,handle,name,avatar_url) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s)",
            (
                channel_id,
                profile_id,
                identity.provider,
                identity.channel_id,
                identity.handle,
                identity.name,
                identity.avatar_url,
            ),
        )
        return channel_id
    connection.execute(
        "UPDATE streamer_channels SET profile_id=%s,channel_id=%s,handle=COALESCE(%s,handle),"
        "name=COALESCE(%s,name),avatar_url=COALESCE(%s,avatar_url) WHERE id=%s",
        (
            profile_id,
            identity.channel_id,
            identity.handle,
            identity.name,
            identity.avatar_url,
            existing["id"],
        ),
    )
    return str(existing["id"])


def sync_channel_watches(connection: Connection[Row], channel: Row, profile_id: str | None) -> None:
    keys = (
        [channel["channel_id"], channel["handle"]] if channel["handle"] else [channel["channel_id"]]
    )
    connection.execute(
        "UPDATE watched_channels SET profile_id=%s,updated_at=now() "
        "WHERE provider=%s AND channel_id=ANY(%s) AND profile_id IS DISTINCT FROM %s",
        (profile_id, channel["provider"], keys, profile_id),
    )


def profile_channels(connection: Connection[Row], profile_id: str) -> list[Row]:
    rows = connection.execute(
        "SELECT id,provider,channel_id,handle,name,avatar_url FROM streamer_channels "
        "WHERE profile_id=%s ORDER BY created_at,id",
        (profile_id,),
    ).fetchall()
    for row in rows:
        row["url"] = channel_page_url(ChannelIdentity(row["provider"], row["channel_id"]))
    return rows

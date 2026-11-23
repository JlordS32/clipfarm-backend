from typing import Any
from uuid import uuid4

from psycopg import Connection
from psycopg.types.json import Jsonb

from clip_factory.features.jobs import record_event
from clip_factory.features.processing import (
    CUSTOM_LAYOUT_PREFIX,
    DEFAULT_CLIP_LAYOUT,
    CustomLayoutSpec,
    custom_layout_id,
)
from clip_factory.infrastructure.database import Database

from .contracts import MAXIMUM_LAYOUTS, LayoutCreate, LayoutUpdate

Row = dict[str, Any]
COLUMNS = "id,name,spec,created_at,updated_at"


def custom_layout_spec(
    connection: Connection[Row], preference: str | None
) -> CustomLayoutSpec | None:
    """The saved layout a `custom:<id>` preference names, or None for a built-in preference or a layout that
    has since been deleted."""
    identifier = custom_layout_id(preference or "")
    if identifier is None:
        return None
    row = connection.execute(
        "SELECT spec FROM clip_layouts WHERE id=%s AND deleted_at IS NULL", (identifier,)
    ).fetchone()
    return CustomLayoutSpec.model_validate(row["spec"]) if row else None


def ensure_layout_preference(connection: Connection[Row], preference: str | None) -> None:
    """Rejects a `custom:<id>` preference whose layout does not exist, before it is saved anywhere."""
    if (
        custom_layout_id(preference or "") is not None
        and custom_layout_spec(connection, preference) is None
    ):
        raise LookupError("Layout not found")


class LayoutStore:
    def __init__(self, database: Database) -> None:
        self.db = database

    def list(self) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                f"SELECT {COLUMNS} FROM clip_layouts WHERE deleted_at IS NULL ORDER BY lower(name),id"
            ).fetchall()

    def get(self, layout_id: str) -> Row:
        with self.db.connection() as connection:
            row = connection.execute(
                f"SELECT {COLUMNS} FROM clip_layouts WHERE id=%s AND deleted_at IS NULL",
                (layout_id,),
            ).fetchone()
        if row is None:
            raise LookupError("Layout not found")
        return row

    def create(self, command: LayoutCreate) -> Row:
        with self.db.connection() as connection:
            count = connection.execute(
                "SELECT count(*) AS count FROM clip_layouts WHERE deleted_at IS NULL"
            ).fetchone()
            assert count is not None
            if count["count"] >= MAXIMUM_LAYOUTS:
                raise ValueError("Layout limit reached")
            row = connection.execute(
                f"INSERT INTO clip_layouts(id,name,spec) VALUES(%s,%s,%s) RETURNING {COLUMNS}",
                (str(uuid4()), command.name, Jsonb(command.spec.model_dump())),
            ).fetchone()
            assert row is not None
            record_event(
                connection, None, "layout_saved", {"layout_id": row["id"], "name": row["name"]}
            )
        return row

    def update(self, layout_id: str, command: LayoutUpdate) -> Row:
        # A saved layout can change freely: every run copies the layout it renders with, so clips already
        # made, and their edits, keep the layout they were made with.
        with self.db.connection() as connection:
            row = connection.execute(
                f"UPDATE clip_layouts SET name=COALESCE(%s,name),spec=COALESCE(%s,spec),updated_at=now() "
                f"WHERE id=%s AND deleted_at IS NULL RETURNING {COLUMNS}",
                (
                    command.name,
                    Jsonb(command.spec.model_dump()) if command.spec is not None else None,
                    layout_id,
                ),
            ).fetchone()
            if row is None:
                raise LookupError("Layout not found")
            record_event(
                connection, None, "layout_saved", {"layout_id": row["id"], "name": row["name"]}
            )
        return row

    def delete(self, layout_id: str) -> None:
        """Removes a layout. Recordings and the workspace default that chose it go back to the workspace
        default and automatic choice respectively."""
        preference = f"{CUSTOM_LAYOUT_PREFIX}{layout_id}"
        with self.db.connection() as connection:
            row = connection.execute(
                "UPDATE clip_layouts SET deleted_at=now(),updated_at=now() "
                "WHERE id=%s AND deleted_at IS NULL RETURNING name",
                (layout_id,),
            ).fetchone()
            if row is None:
                raise LookupError("Layout not found")
            connection.execute(
                "UPDATE recording_scans SET clip_layout=NULL,updated_at=now() WHERE clip_layout=%s",
                (preference,),
            )
            connection.execute(
                "UPDATE app_settings SET settings=settings || %s,updated_at=now() "
                "WHERE settings->>'default_clip_layout'=%s",
                (Jsonb({"default_clip_layout": DEFAULT_CLIP_LAYOUT}), preference),
            )
            record_event(
                connection, None, "layout_deleted", {"layout_id": layout_id, "name": row["name"]}
            )

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from clip_factory.features.jobs import record_event
from clip_factory.infrastructure.database import Database

Row = dict[str, Any]
MAXIMUM_BATCH = 200


class ClipBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    run_ids: list[str] = Field(min_length=1, max_length=MAXIMUM_BATCH)


class ClipArchive:
    """Deleted clips wait here, hidden everywhere else but with their files, until restored or purged."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def clips(self) -> list[Row]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT r.id AS run_id,r.profile_id,r.disposition,r.current_revision_id,"
                "r.clip_archived_at AS archived_at,c.artifact_id,c.decision->>'title' AS title,"
                "c.technical->'duration_ms' AS duration_ms,a.size_bytes "
                "FROM runs r JOIN clip_revisions c ON c.id=r.current_revision_id "
                "LEFT JOIN artifacts a ON a.id=c.artifact_id "
                "WHERE r.clip_archived_at IS NOT NULL AND r.clip_deleted_at IS NULL AND r.deleted_at IS NULL "
                "ORDER BY r.clip_archived_at DESC,r.id"
            ).fetchall()

    def archive(self, run_ids: list[str]) -> list[str]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "UPDATE runs SET clip_archived_at=now(),updated_at=now() WHERE id=ANY(%s) "
                "AND current_revision_id IS NOT NULL AND clip_archived_at IS NULL "
                "AND clip_deleted_at IS NULL AND deleted_at IS NULL RETURNING id",
                (run_ids,),
            ).fetchall()
            archived = [row["id"] for row in rows]
            if archived:
                record_event(connection, None, "clips_archived", {"run_ids": archived})
        return archived

    def archive_rejected(self) -> list[str]:
        """Every clip the owner rejected and has not approved since."""
        with self.db.connection() as connection:
            rows = connection.execute(
                "SELECT id FROM runs WHERE disposition='reject' AND approved_revision_id IS NULL "
                "AND current_revision_id IS NOT NULL AND clip_archived_at IS NULL "
                "AND clip_deleted_at IS NULL AND deleted_at IS NULL"
            ).fetchall()
        return self.archive([row["id"] for row in rows]) if rows else []

    def restore(self, run_ids: list[str]) -> list[str]:
        with self.db.connection() as connection:
            rows = connection.execute(
                "UPDATE runs SET clip_archived_at=NULL,updated_at=now() WHERE id=ANY(%s) "
                "AND clip_archived_at IS NOT NULL AND clip_deleted_at IS NULL RETURNING id",
                (run_ids,),
            ).fetchall()
            restored = [row["id"] for row in rows]
            if restored:
                record_event(connection, None, "clips_restored", {"run_ids": restored})
        return restored

from typing import Any

from clip_factory.features.jobs import record_event
from clip_factory.infrastructure.database import Database

REVIEW_ACTIONS = {"approve", "reject", "changes_requested"}
PAGE_SIZE = 50
MAX_PAGE_SIZE = 100


class ClipReviews:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_clips(
        self,
        limit: int = PAGE_SIZE,
        before: int | None = None,
        profile_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.connection() as connection:
            return connection.execute(
                "SELECT r.id AS run_id,r.state,r.disposition,r.current_revision_id,"
                "r.approved_revision_id,r.profile_id,c.artifact_id,c.decision,c.technical,"
                "c.assessment,c.created_at "
                "FROM runs r JOIN clip_revisions c ON c.id=r.current_revision_id "
                "WHERE r.deleted_at IS NULL AND r.clip_deleted_at IS NULL "
                "AND (%s::bigint IS NULL OR c.id<%s) AND (%s::text IS NULL OR r.profile_id=%s) "
                "ORDER BY c.id DESC LIMIT %s",
                (before, before, profile_id, profile_id, max(1, min(limit, MAX_PAGE_SIZE))),
            ).fetchall()

    def get_clip(self, run_id: str) -> dict[str, Any] | None:
        with self.db.connection() as connection:
            run = connection.execute(
                "SELECT id AS run_id,state,disposition,current_revision_id,approved_revision_id,"
                "profile_id FROM runs WHERE id=%s AND current_revision_id IS NOT NULL "
                "AND deleted_at IS NULL AND clip_deleted_at IS NULL",
                (run_id,),
            ).fetchone()
            if run:
                run["revisions"] = connection.execute(
                    "SELECT * FROM clip_revisions WHERE run_id=%s ORDER BY id",
                    (run_id,),
                ).fetchall()
                run["reviews"] = connection.execute(
                    "SELECT * FROM reviews WHERE run_id=%s ORDER BY id",
                    (run_id,),
                ).fetchall()
            return run

    def review(self, run_id: str, expected_revision_id: int, action: str) -> dict[str, Any]:
        if action not in REVIEW_ACTIONS:
            raise ValueError("Invalid review action")
        with self.db.connection() as connection:
            run = connection.execute(
                "SELECT * FROM runs WHERE id=%s AND deleted_at IS NULL "
                "AND clip_deleted_at IS NULL FOR UPDATE",
                (run_id,),
            ).fetchone()
            if run is None:
                raise LookupError("Run not found")
            if run["current_revision_id"] != expected_revision_id:
                raise ValueError("Review revision is no longer current")
            if run["state"] != "succeeded":
                raise ValueError("Review requires a completed run")
            row = connection.execute(
                "INSERT INTO reviews(run_id,revision_id,action) VALUES(%s,%s,%s) RETURNING *",
                (run_id, expected_revision_id, action),
            ).fetchone()
            assert row is not None
            connection.execute(
                "UPDATE runs SET approved_revision_id=%s,disposition=%s,updated_at=now() WHERE id=%s",
                (expected_revision_id if action == "approve" else None, action, run_id),
            )
            record_event(
                connection,
                run_id,
                "reviewed",
                {"revision_id": expected_revision_id, "action": action},
            )
            return row

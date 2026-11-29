from typing import Literal, Self

from psycopg import sql
from pydantic import AwareDatetime, BaseModel, Field, model_validator

PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
MAX_QUERY_LENGTH = 200

ClipStatus = Literal["review", "approved", "rejected", "changes_requested", "other"]
Publication = Literal["published", "not_published"]


class ClipGalleryFilters(BaseModel):
    limit: int = Field(default=PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)
    cursor_at: AwareDatetime | None = None
    cursor_id: int | None = Field(default=None, gt=0)
    profile_id: str | None = Field(default=None, min_length=1, max_length=MAX_QUERY_LENGTH)
    scan_id: str | None = Field(default=None, min_length=1, max_length=MAX_QUERY_LENGTH)
    q: str | None = Field(default=None, max_length=MAX_QUERY_LENGTH)
    status: ClipStatus | None = None
    # Whether a clip is published anywhere yet.
    publication: Publication | None = None
    rendered_from: AwareDatetime | None = None
    rendered_before: AwareDatetime | None = None
    min_duration_ms: int | None = Field(default=None, ge=1)
    max_duration_ms: int | None = Field(default=None, ge=1)
    sort: Literal["newest", "oldest"] = "newest"

    @model_validator(mode="after")
    def validate_ranges(self) -> Self:
        if (self.cursor_at is None) != (self.cursor_id is None):
            raise ValueError("Send both cursor_at and cursor_id")
        if (
            self.rendered_from
            and self.rendered_before
            and self.rendered_from >= self.rendered_before
        ):
            raise ValueError("The render date range must have a start before its end")
        if (
            self.min_duration_ms is not None
            and self.max_duration_ms is not None
            and self.min_duration_ms > self.max_duration_ms
        ):
            raise ValueError("Minimum duration exceeds maximum duration")
        return self


CLIP_LIST = sql.SQL("""
    SELECT r.id AS run_id, r.state, r.disposition, r.current_revision_id,
           r.approved_revision_id, r.profile_id, c.artifact_id, c.decision, c.technical,
           c.assessment, c.created_at,
           EXISTS (SELECT 1 FROM publications p WHERE p.run_id = r.id AND p.state = 'published')
               AS published,
           -- The platforms a clip is published on, and whether an upload is still waiting or on its way.
           ARRAY(SELECT DISTINCT pc.provider FROM publications p
                 JOIN publishing_channels pc ON pc.id = p.channel_id
                 WHERE p.run_id = r.id AND p.state = 'published' ORDER BY pc.provider) AS published_on,
           EXISTS (SELECT 1 FROM publications p WHERE p.run_id = r.id
                   AND p.state IN ('queued', 'uploading', 'processing')) AS publishing
    FROM runs r
    JOIN clip_revisions c ON c.id = r.current_revision_id
    WHERE r.deleted_at IS NULL AND r.clip_deleted_at IS NULL AND r.clip_archived_at IS NULL
    {filters}
    ORDER BY {ordering}
    LIMIT %(limit)s
""")

STATUS_FILTER = sql.SQL("""
    AND CASE
        WHEN r.approved_revision_id = c.id THEN 'approved'
        WHEN r.disposition = 'reject' THEN 'rejected'
        WHEN r.disposition = 'changes_requested' THEN 'changes_requested'
        WHEN r.state = 'succeeded' THEN 'review'
        ELSE 'other'
    END = %(status)s
""")

DURATION = sql.SQL("""
    CASE WHEN jsonb_typeof(c.technical->'duration_ms') = 'number'
         THEN (c.technical->>'duration_ms')::numeric
    END
""")

FILTERS = {
    "profile_id": sql.SQL("AND r.profile_id = %(profile_id)s"),
    "scan_id": sql.SQL(
        "AND EXISTS (SELECT 1 FROM scan_candidates sc WHERE sc.run_id = r.id AND sc.scan_id = %(scan_id)s)"
    ),
    "q": sql.SQL("""
        AND strpos(lower(coalesce(nullif(c.decision->>'title', ''), 'Clip ' || c.id::text)),
                   lower(%(q)s)) > 0
    """),
    "status": STATUS_FILTER,
    "publication": sql.SQL(
        "AND EXISTS (SELECT 1 FROM publications p WHERE p.run_id = r.id AND p.state = 'published') "
        "= (%(publication)s = 'published')"
    ),
    "rendered_from": sql.SQL("AND c.created_at >= %(rendered_from)s"),
    "rendered_before": sql.SQL("AND c.created_at < %(rendered_before)s"),
    "min_duration_ms": sql.SQL("AND ({}) >= %(min_duration_ms)s").format(DURATION),
    "max_duration_ms": sql.SQL("AND ({}) <= %(max_duration_ms)s").format(DURATION),
}


def clip_list_query(
    limit: int, before: int | None, profile_id: str | None
) -> tuple[sql.Composed, dict[str, object]]:
    return (
        CLIP_LIST.format(
            filters=sql.SQL("""
                AND (%(before)s::bigint IS NULL OR c.id < %(before)s)
                AND (%(profile_id)s::text IS NULL OR r.profile_id = %(profile_id)s)
            """),
            ordering=sql.SQL("c.id DESC"),
        ),
        {"before": before, "profile_id": profile_id, "limit": max(1, min(limit, MAX_PAGE_SIZE))},
    )


def clip_gallery_query(filters: ClipGalleryFilters) -> tuple[sql.Composed, dict[str, object]]:
    parameters = filters.model_dump(exclude_none=True, exclude={"sort"})
    if filters.q is not None:
        parameters["q"] = filters.q.strip()
    predicates: list[sql.Composable] = [
        predicate for name, predicate in FILTERS.items() if parameters.get(name)
    ]
    oldest = filters.sort == "oldest"
    if filters.cursor_at is not None:
        predicates.append(
            sql.SQL("AND (c.created_at, c.id) {} (%(cursor_at)s, %(cursor_id)s)").format(
                sql.SQL(">") if oldest else sql.SQL("<")
            )
        )
    return (
        CLIP_LIST.format(
            filters=sql.SQL("\n").join(predicates),
            ordering=sql.SQL("c.created_at ASC, c.id ASC")
            if oldest
            else sql.SQL("c.created_at DESC, c.id DESC"),
        ),
        parameters,
    )

from typing import Literal, Self

from psycopg import sql
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from .contracts import DEFAULT_PAGE_SIZE, MAXIMUM_PAGE_SIZE

MAXIMUM_FILTER_LENGTH = 200


class RecordingLibraryFilters(BaseModel):
    limit: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAXIMUM_PAGE_SIZE)
    cursor_at: AwareDatetime | None = None
    cursor_id: str | None = Field(default=None, min_length=1, max_length=MAXIMUM_FILTER_LENGTH)
    q: str | None = Field(default=None, max_length=MAXIMUM_FILTER_LENGTH)
    profile_id: str | None = Field(default=None, min_length=1, max_length=MAXIMUM_FILTER_LENGTH)
    unassigned: bool = False
    provider: Literal["youtube", "twitch"] | None = None
    state: Literal["active", "ready", "partial", "failed", "no_candidates", "cancelled"] | None = (
        None
    )
    sort: Literal["newest", "oldest"] = "newest"

    @field_validator("q", "profile_id", "cursor_id")
    @classmethod
    def reject_null_characters(cls, value: str | None) -> str | None:
        if value is not None and "\x00" in value:
            raise ValueError("Filter text cannot contain a null character")
        return value

    @model_validator(mode="after")
    def validate_filters(self) -> Self:
        if (self.cursor_at is None) != (self.cursor_id is None):
            raise ValueError("Send both cursor_at and cursor_id")
        if self.profile_id and self.unassigned:
            raise ValueError("Select a streamer or unassigned recordings")
        return self


SCAN_SUMMARIES = sql.SQL("""
    SELECT s.id, s.url, s.model, s.name, s.state, s.reason, s.creator, s.profile_id,
           s.duration_ms, s.scan_end_ms, s.scanned_through_ms, s.max_candidates,
           s.suppressed_candidates, s.created_at, s.updated_at, s.finished_at,
           (SELECT count(*) FROM scan_candidates c WHERE c.scan_id = s.id
            AND c.state <> 'retired') AS candidate_count
    FROM recording_scans s
    WHERE s.deleted_at IS NULL
    {filters}
    ORDER BY {ordering}
    LIMIT %(limit)s
""")
NEWEST_FIRST = sql.SQL("s.created_at DESC, s.id DESC")
OLDEST_FIRST = sql.SQL("s.created_at ASC, s.id ASC")

FILTERS = {
    "q": sql.SQL("""
        AND (
            strpos(lower(concat_ws(' ', s.name, s.creator, s.url)), lower(%(q)s)) > 0
            OR EXISTS (
                SELECT 1 FROM streamer_profiles p
                WHERE p.id = s.profile_id AND strpos(lower(p.name), lower(%(q)s)) > 0
            )
        )
    """),
    "profile_id": sql.SQL("AND s.profile_id = %(profile_id)s"),
    "unassigned": sql.SQL("AND s.profile_id IS NULL"),
    "provider": sql.SQL("""
        AND CASE lower(split_part(s.url, '/', 3))
            WHEN 'www.youtube.com' THEN 'youtube'
            WHEN 'youtube.com' THEN 'youtube'
            WHEN 'youtu.be' THEN 'youtube'
            WHEN 'www.twitch.tv' THEN 'twitch'
            WHEN 'twitch.tv' THEN 'twitch'
        END = %(provider)s
    """),
}


def scan_list_query(
    limit: int, before: str | None, profile_id: str | None, before_id: str | None = None
) -> tuple[sql.Composed, dict[str, object]]:
    return (
        SCAN_SUMMARIES.format(
            filters=sql.SQL("""
                AND (%(before)s::timestamptz IS NULL
                     OR (%(before_id)s::text IS NULL AND s.created_at < %(before)s::timestamptz)
                     OR (s.created_at, s.id) < (%(before)s::timestamptz, %(before_id)s::text))
                AND (%(profile_id)s::text IS NULL OR s.profile_id = %(profile_id)s)
            """),
            ordering=NEWEST_FIRST,
        ),
        {
            "limit": max(1, min(limit, MAXIMUM_PAGE_SIZE)),
            "before": before,
            "before_id": before_id,
            "profile_id": profile_id,
        },
    )


def recording_library_query(
    filters: RecordingLibraryFilters,
) -> tuple[sql.Composed, dict[str, object]]:
    values = filters.model_dump(exclude_none=True, exclude={"sort"})
    if filters.q is not None:
        values["q"] = filters.q.strip()
    clauses: list[sql.Composable] = [clause for key, clause in FILTERS.items() if values.get(key)]
    if filters.state == "active":
        clauses.append(sql.SQL("AND s.state IN ('queued', 'scanning')"))
    elif filters.state:
        clauses.append(sql.SQL("AND s.state = %(state)s"))
    oldest_first = filters.sort == "oldest"
    if filters.cursor_at is not None:
        clauses.append(
            sql.SQL("AND (s.created_at, s.id) {} (%(cursor_at)s, %(cursor_id)s)").format(
                sql.SQL(">") if oldest_first else sql.SQL("<")
            )
        )
    return (
        SCAN_SUMMARIES.format(
            filters=sql.SQL("\n").join(clauses),
            ordering=OLDEST_FIRST if oldest_first else NEWEST_FIRST,
        ),
        values,
    )

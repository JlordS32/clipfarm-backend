from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Platform = Literal["youtube", "twitch"]
# How a recorded moment becomes a clip: the AI editor within budget, a deterministic cut, or left for the owner.
ClipMode = Literal["editor", "deterministic", "proposals"]
# Who approves a clip: the owner in Review, or the AI editor within budget.
ReviewMode = Literal["owner", "editor"]
WORD_LIST_MAXIMUM = 20
WORD_MAXIMUM = 100
DAYS_IN_WEEK = 7
VIEWERS_MAXIMUM = 100_000_000
MINUTES_IN_DAY = 24 * 60


def _clean_words(values: tuple[str, ...]) -> tuple[str, ...]:
    words = tuple(dict.fromkeys(value.strip() for value in values if value.strip()))
    if any(len(word) > WORD_MAXIMUM for word in words):
        raise ValueError(f"Keep each word or category to {WORD_MAXIMUM} characters")
    return words


class Conditions(BaseModel):
    """What must all be true of a live stream for a rule to apply. An empty condition matches anything."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    platforms: tuple[Platform, ...] = ()
    categories_include: tuple[str, ...] = Field(default=(), max_length=WORD_LIST_MAXIMUM)
    categories_exclude: tuple[str, ...] = Field(default=(), max_length=WORD_LIST_MAXIMUM)
    title_includes: tuple[str, ...] = Field(default=(), max_length=WORD_LIST_MAXIMUM)
    title_excludes: tuple[str, ...] = Field(default=(), max_length=WORD_LIST_MAXIMUM)
    # 0 is Monday. Days and hours are read in `timezone`, the owner's own.
    days: tuple[int, ...] = ()
    start_hour: int | None = Field(default=None, ge=0, le=23)
    end_hour: int | None = Field(default=None, ge=1, le=24)
    timezone: str = Field(default="UTC", max_length=64)
    min_viewers: int | None = Field(default=None, ge=0, le=VIEWERS_MAXIMUM)
    min_minutes_live: int | None = Field(default=None, ge=0, le=MINUTES_IN_DAY)

    @field_validator("categories_include", "categories_exclude", "title_includes", "title_excludes")
    @classmethod
    def clean(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_words(value)

    @field_validator("days")
    @classmethod
    def valid_days(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(not 0 <= day < DAYS_IN_WEEK for day in value):
            raise ValueError("Days run from 0 (Monday) to 6 (Sunday)")
        return tuple(sorted(set(value)))

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Choose a known time zone") from None
        return value

    @model_validator(mode="after")
    def whole_window(self) -> Self:
        if (self.start_hour is None) != (self.end_hour is None):
            raise ValueError("Give both the start and the end hour, or neither")
        if self.start_hour is not None and self.start_hour == self.end_hour:
            raise ValueError("The start and end hour must differ")
        return self


class Actions(BaseModel):
    """What happens while a rule applies. Only `record` acts today; the rest is kept with each recording for the
    clipping, review and publishing phases."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record: bool = True
    clip_mode: ClipMode = "editor"
    clips_per_hour: int = Field(default=6, ge=1, le=60)
    review: ReviewMode = "owner"
    publish_channel_ids: tuple[int, ...] = Field(default=(), max_length=20)


class RuleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    # None applies the rule to every automated profile.
    profile_id: str | None = Field(default=None, min_length=1, max_length=200)
    enabled: bool = True
    conditions: Conditions = Conditions()
    actions: Actions = Actions()

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        clean = " ".join(value.split())
        if not clean:
            raise ValueError("Name the rule")
        return clean

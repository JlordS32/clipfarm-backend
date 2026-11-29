from collections.abc import Callable
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from clip_factory.features.providers import ProviderError, resolve_channel_link

from .contracts import WatchConfig
from .profiles import (
    MAXIMUM_AVATAR_LENGTH,
    MAXIMUM_NAME_LENGTH,
    MAXIMUM_NOTES_LENGTH,
    ChannelAlreadyLinked,
    StreamerProfiles,
)
from .service import Streamers


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str | None = Field(default=None, max_length=MAXIMUM_NAME_LENGTH)
    notes: str | None = Field(default=None, max_length=MAXIMUM_NOTES_LENGTH)

    @field_validator("name")
    @classmethod
    def trimmed_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Streamer name must be 1-200 characters")
        return stripped

    @model_validator(mode="after")
    def has_change(self) -> "ProfileUpdate":
        if self.name is None and "notes" not in self.model_fields_set:
            raise ValueError("A name or notes change is required")
        return self


class CreateCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    url: str = Field(min_length=1, max_length=2000)
    # Empty takes the channel's own name.
    name: str | None = Field(default=None, max_length=MAXIMUM_NAME_LENGTH)


class MergeCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_id: str = Field(min_length=1, max_length=200)
    target_id: str = Field(min_length=1, max_length=200)


class ChannelCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    url: str = Field(min_length=1, max_length=2000)
    replace_id: str | None = Field(default=None, min_length=1, max_length=200)


class AvatarCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    avatar: str | None = Field(max_length=MAXIMUM_AVATAR_LENGTH)


class WatchStateCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool
    scope: Literal["capture", "candidates"] = "capture"


def register_stream_routes(
    app: FastAPI,
    streamers: Streamers,
    status: Callable[[], dict[str, Any]],
    sanitize: Callable[[Any], Any],
    profiles: StreamerProfiles | None = None,
) -> None:
    owned = profiles or StreamerProfiles(streamers.db)

    def present_profile(profile: dict[str, Any]) -> Any:
        data = sanitize(profile)
        # Validated icon bytes can contain slash sequences that look like local paths.
        data["avatar_url"] = profile["avatar_url"]
        return data

    @app.get("/v1/live/status")
    def get_status() -> Any:
        return sanitize(status())

    @app.get("/v1/watches")
    def get_watches() -> Any:
        return sanitize(streamers.list_watches())

    @app.post("/v1/watches", status_code=201)
    def put_watch(config: WatchConfig) -> Any:
        return sanitize(streamers.upsert_watch(config))

    @app.post("/v1/watches/{watch_id}/state")
    def watch_state(watch_id: str, command: WatchStateCommand) -> Any:
        if streamers.get_watch(watch_id) is None:
            raise HTTPException(status_code=404, detail="Watch not found")
        streamers.set_enabled(
            watch_id, command.enabled, candidates_only=command.scope == "candidates"
        )
        return sanitize(streamers.get_watch(watch_id))

    @app.get("/v1/streamers")
    def list_streamers() -> Any:
        return [present_profile(profile) for profile in owned.list_profiles()]

    def channel_from(url: str) -> Any:
        try:
            return resolve_channel_link(url)
        except ValueError:
            raise HTTPException(
                status_code=422, detail="Paste a public YouTube channel, video or Twitch link"
            ) from None
        except ProviderError:
            raise HTTPException(
                status_code=422,
                detail="Could not find the channel. Check the link or try its channel page",
            ) from None

    @app.post("/v1/streamers", status_code=201)
    def create_streamer(command: CreateCommand) -> Any:
        identity = channel_from(command.url)
        try:
            return present_profile(owned.create(identity, (command.name or "").strip() or None))
        except ChannelAlreadyLinked as error:
            raise HTTPException(status_code=409, detail=str(error)) from None

    @app.get("/v1/streamers/{profile_id}")
    def get_streamer(profile_id: str) -> Any:
        return present_profile(owned.get(profile_id))

    @app.post("/v1/streamers/merge")
    def merge_streamers(command: MergeCommand) -> Any:
        return present_profile(owned.merge(command.source_id, command.target_id))

    @app.post("/v1/streamers/{profile_id}")
    def update_streamer(profile_id: str, command: ProfileUpdate) -> Any:
        notes = (command.notes or "") if "notes" in command.model_fields_set else None
        return present_profile(owned.update(profile_id, name=command.name, notes=notes))

    @app.post("/v1/streamers/{profile_id}/channels")
    def link_channel(profile_id: str, command: ChannelCommand) -> Any:
        identity = channel_from(command.url)
        try:
            return present_profile(owned.link_channel(profile_id, identity, command.replace_id))
        except ChannelAlreadyLinked as error:
            raise HTTPException(status_code=409, detail=str(error)) from None

    @app.delete("/v1/streamers/{profile_id}/channels/{channel_id}")
    def unlink_channel(profile_id: str, channel_id: str) -> Any:
        return present_profile(owned.unlink_channel(profile_id, channel_id))

    @app.post("/v1/streamers/{profile_id}/avatar")
    def set_avatar(profile_id: str, command: AvatarCommand) -> Any:
        try:
            return present_profile(owned.set_avatar(profile_id, command.avatar))
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None

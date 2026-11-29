from typing import Any

from clip_factory.features.streamers import StreamerProfiles, Streamers, WatchConfig

from .store import AutomationStore

Row = dict[str, Any]


class Automations:
    """Turns a streamer profile's automation on or off. An automated profile is observed on every channel linked
    to it, through the same watches the JSON file and `POST /v1/watches` manage."""

    def __init__(
        self, store: AutomationStore, streamers: Streamers, profiles: StreamerProfiles
    ) -> None:
        self.store = store
        self.streamers = streamers
        self.profiles = profiles

    def set_profile(self, profile_id: str, enabled: bool, model: str) -> Row:
        profile = self.profiles.get(profile_id)
        self.store.set_profile(profile_id, enabled)
        watched = {(watch["provider"], watch["channel_id"]): watch for watch in profile["watches"]}
        for channel in profile["channels"]:
            watch = watched.get((channel["provider"], channel["channel_id"]))
            if enabled and watch is None:
                self.streamers.upsert_watch(
                    WatchConfig(
                        provider=channel["provider"],
                        channel_id=channel["channel_id"],
                        creator=profile["name"],
                        model=model,
                    )
                )
            elif watch is not None and watch["enabled"] != enabled:
                self.streamers.set_enabled(watch["id"], enabled)
        return self.overview()

    def overview(self) -> Row:
        return {"profiles": self.store.automated_profiles(), "rules": self.store.rules()}

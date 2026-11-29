import logging
from collections.abc import Callable

from clip_factory.features.credentials import SecretStore
from clip_factory.features.providers import (
    StoredTwitchCredentials,
    StreamProvider,
    TwitchProvider,
    YouTubeProvider,
)
from clip_factory.features.streamers import CaptureGate, Observation, OwnershipLost, Streamers
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)


def stream_providers(database: Database) -> Callable[[str], StreamProvider]:
    """Providers by name. Twitch reads its credentials from the secret store on each use."""
    twitch = TwitchProvider(StoredTwitchCredentials(SecretStore(database)))

    def provider_for(name: str) -> StreamProvider:
        if name == "youtube":
            return YouTubeProvider()
        if name == "twitch":
            return twitch
        raise ValueError("Unsupported stream provider")

    return provider_for


def observe_once(
    streamers: Streamers,
    owner: str,
    provider_factory: Callable[[str], StreamProvider] | None = None,
    gate: CaptureGate | None = None,
) -> int:
    provider_factory = provider_factory or stream_providers(streamers.db)
    token = streamers.acquire_leadership(owner)
    if token is None:
        return 0
    observed = 0
    try:
        for watch_id, config in streamers.due_watches(owner, token):
            if not streamers.renew_leadership(owner, token):
                raise OwnershipLost("Observer leadership expired")
            try:
                fact = provider_factory(config.provider).observe(config.channel_id)
                observation = Observation(
                    state=fact.state,
                    broadcast_id=fact.broadcast_id,
                    original_url=fact.original_url,
                    category=fact.category,
                    title=fact.title,
                    chat_state=fact.chat_state,
                    reason=fact.reason,
                    viewers=fact.viewers,
                    started_at=fact.started_at,
                )
            except (OSError, ValueError, RuntimeError) as error:
                log_event(
                    logger, logging.WARNING, "live.watch.unavailable", watch=watch_id, reason=error
                )
                observation = Observation(state="unknown", reason="provider_check_failed")
            if not streamers.record_observation(watch_id, observation, owner, token, gate):
                raise OwnershipLost("Observer leadership expired during provider check")
            observed += 1
        streamers.reconcile()
    finally:
        streamers.release_leadership(owner, token)
    return observed

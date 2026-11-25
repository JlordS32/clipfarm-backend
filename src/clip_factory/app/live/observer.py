import logging
from collections.abc import Callable

from clip_factory.features.providers import (
    StreamProvider,
    TwitchCredentials,
    TwitchProvider,
    YouTubeProvider,
)
from clip_factory.features.streamers import Observation, OwnershipLost, Streamers
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)


def provider_for(name: str) -> StreamProvider:
    if name == "youtube":
        return YouTubeProvider()
    if name == "twitch":
        return TwitchProvider(TwitchCredentials.from_env())
    raise ValueError("Unsupported stream provider")


def observe_once(
    streamers: Streamers,
    owner: str,
    provider_factory: Callable[[str], StreamProvider] = provider_for,
) -> int:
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
                )
            except (OSError, ValueError, RuntimeError) as error:
                log_event(
                    logger, logging.WARNING, "live.watch.unavailable", watch=watch_id, reason=error
                )
                observation = Observation(state="unknown", reason="provider_check_failed")
            if not streamers.record_observation(watch_id, observation, owner, token):
                raise OwnershipLost("Observer leadership expired during provider check")
            observed += 1
        streamers.reconcile()
    finally:
        streamers.release_leadership(owner, token)
    return observed

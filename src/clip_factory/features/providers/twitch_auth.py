"""Twitch credentials kept in the secret store: the owner's client ID and secret, and a backend-managed app token."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from clip_factory.features.credentials import (
    SECRET_GROUPS,
    CheckOutcome,
    ManagedValue,
    SecretRefused,
    SecretStore,
    SecretsUnavailable,
)
from clip_factory.infrastructure.logging import log_event

from .contracts import ProviderError
from .twitch import HelixRequest, TwitchCredentials, request_app_token, request_helix

logger = logging.getLogger(__name__)
TWITCH = SECRET_GROUPS["twitch"]
APP_TOKEN = "app_token"
# Renew this long before Twitch's stated expiry, so a token never lapses mid-observation.
REFRESH_MARGIN = timedelta(hours=1)
TokenRequest = Callable[[str, str], tuple[str, int]]
_CHECK_REASONS = {
    "auth_required": "Twitch refused this client ID and secret",
    "provider_rate_limited": "Twitch is rate limiting requests; try again in a minute",
    "provider_unavailable": "Could not reach Twitch",
}


def _token(
    client_id: str, client_secret: str, request: TokenRequest, now: datetime
) -> ManagedValue:
    token, lifetime = request(client_id, client_secret)
    return ManagedValue(token, now + timedelta(seconds=lifetime))


def twitch_checker(
    request_token: TokenRequest = request_app_token,
    helix: HelixRequest = request_helix,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[dict[str, str]], CheckOutcome]:
    """Proves a client ID and secret work: obtain an app token, then make one Helix read with it."""

    def check(values: dict[str, str]) -> CheckOutcome:
        try:
            token = _token(values["client_id"], values["client_secret"], request_token, clock())
            helix("users", {"login": "twitch"}, TwitchCredentials(values["client_id"], token.value))
        except ProviderError as error:
            raise SecretRefused(
                _CHECK_REASONS.get(error.reason, "Twitch gave an unexpected answer")
            ) from None
        return CheckOutcome("Twitch accepted these credentials", {APP_TOKEN: token})

    return check


class StoredTwitchCredentials:
    """Reads Twitch credentials from the secret store and renews the app token before or after it lapses."""

    def __init__(
        self,
        store: SecretStore,
        request_token: TokenRequest = request_app_token,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.store = store
        self.request_token = request_token
        self.clock = clock

    def current(self) -> TwitchCredentials | None:
        values = self._values()
        if values is None:
            return None
        token = values.get(APP_TOKEN)
        expires_at = self.store.expiry(TWITCH, APP_TOKEN)
        if token and expires_at and expires_at - self.clock() > REFRESH_MARGIN:
            return TwitchCredentials(values["client_id"], token)
        return self._renew(rejected_token=token)

    def refresh(self, rejected: TwitchCredentials) -> TwitchCredentials | None:
        return self._renew(rejected_token=rejected.app_token)

    def _values(self) -> dict[str, str] | None:
        try:
            values = self.store.read(TWITCH)
        except SecretsUnavailable as error:
            if error.state != "uninitialized":
                log_event(
                    logger, logging.WARNING, "twitch.credentials_unavailable", state=error.state
                )
            return None
        return values if values.get("client_id") and values.get("client_secret") else None

    def _renew(self, rejected_token: str | None) -> TwitchCredentials | None:
        # One renewal across every machine: the others wait, then use the token the first one stored.
        with self.store.exclusive(TWITCH, APP_TOKEN):
            values = self._values()
            if values is None:
                return None
            token = values.get(APP_TOKEN)
            expires_at = self.store.expiry(TWITCH, APP_TOKEN)
            if (
                token
                and token != rejected_token
                and expires_at
                and expires_at - self.clock() > REFRESH_MARGIN
            ):
                return TwitchCredentials(values["client_id"], token)
            try:
                fresh = _token(
                    values["client_id"], values["client_secret"], self.request_token, self.clock()
                )
            except ProviderError as error:
                log_event(
                    logger, logging.WARNING, "twitch.token_refresh_failed", reason=error.reason
                )
                return None
            self.store.save_managed(TWITCH, APP_TOKEN, fresh)
        log_event(logger, logging.INFO, "twitch.token_refreshed")
        return TwitchCredentials(values["client_id"], fresh.value)

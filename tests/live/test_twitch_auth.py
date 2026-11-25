import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from clip_factory.features.credentials import (
    ManagedValue,
    SecretGroup,
    SecretRefused,
    SecretsUnavailable,
)
from clip_factory.features.providers import ProviderError, TwitchCredentials, TwitchProvider
from clip_factory.features.providers.twitch_auth import StoredTwitchCredentials, twitch_checker

NOW = datetime(2026, 11, 25, 12, tzinfo=UTC)


class FakeStore:
    def __init__(
        self, values: dict[str, str], expires_at: datetime | None = None, state: str = "ready"
    ) -> None:
        self.values = values
        self.expires_at = expires_at
        self.state = state
        self.saved: list[ManagedValue] = []
        self.locked = 0

    def read(self, group: SecretGroup) -> dict[str, str]:
        if self.state != "ready":
            raise SecretsUnavailable(self.state, "unavailable")  # type: ignore[arg-type]
        return dict(self.values)

    def expiry(self, group: SecretGroup, field_name: str) -> datetime | None:
        return self.expires_at

    def save_managed(self, group: SecretGroup, field_name: str, managed: ManagedValue) -> None:
        self.saved.append(managed)
        self.values[field_name] = managed.value
        self.expires_at = managed.expires_at

    @contextmanager
    def exclusive(self, group: SecretGroup, field_name: str) -> Iterator[None]:
        self.locked += 1
        yield


def stored(store: FakeStore, tokens: list[str]) -> StoredTwitchCredentials:
    issued = iter(tokens)
    return StoredTwitchCredentials(
        store,  # type: ignore[arg-type]
        request_token=lambda client_id, secret: (next(issued), 3600 * 24),
        clock=lambda: NOW,
    )


PAIR = {"client_id": "client", "client_secret": "secret"}


class StoredTwitchCredentialsTests(unittest.TestCase):
    def test_a_fresh_token_is_used_without_asking_twitch(self) -> None:
        store = FakeStore({**PAIR, "app_token": "fresh"}, NOW + timedelta(days=10))
        self.assertEqual(stored(store, []).current(), TwitchCredentials("client", "fresh"))
        self.assertEqual(store.locked, 0)

    def test_a_missing_or_nearly_expired_token_is_renewed_and_stored(self) -> None:
        for token, expiry in ((None, None), ("old", NOW + timedelta(minutes=10))):
            values = {**PAIR, **({"app_token": token} if token else {})}
            store = FakeStore(values, expiry)
            self.assertEqual(stored(store, ["new"]).current(), TwitchCredentials("client", "new"))
            self.assertEqual(store.saved[0].expires_at, NOW + timedelta(days=1))

    def test_a_rejected_token_is_replaced_unless_another_process_already_did(self) -> None:
        store = FakeStore({**PAIR, "app_token": "revoked"}, NOW + timedelta(days=10))
        source = stored(store, ["replacement"])
        self.assertEqual(
            source.refresh(TwitchCredentials("client", "revoked")),
            TwitchCredentials("client", "replacement"),
        )
        # A second rejection of the old token finds the replacement already stored.
        self.assertEqual(
            source.refresh(TwitchCredentials("client", "revoked")),
            TwitchCredentials("client", "replacement"),
        )
        self.assertEqual(len(store.saved), 1)

    def test_missing_credentials_or_a_locked_store_mean_no_credentials(self) -> None:
        self.assertIsNone(stored(FakeStore({"client_id": "client"}), []).current())
        self.assertIsNone(stored(FakeStore(PAIR, state="locked"), []).current())

    def test_a_refused_secret_gives_no_credentials(self) -> None:
        def refuse(client_id: str, secret: str) -> tuple[str, int]:
            raise ProviderError("auth_required")

        source = StoredTwitchCredentials(FakeStore(dict(PAIR)), refuse, lambda: NOW)  # type: ignore[arg-type]
        self.assertIsNone(source.current())


class ProviderRetryTests(unittest.TestCase):
    def test_observe_retries_once_with_a_replaced_token(self) -> None:
        store = FakeStore({**PAIR, "app_token": "revoked"}, NOW + timedelta(days=10))
        seen: list[str] = []

        def request(
            endpoint: str, query: dict[str, str], credentials: TwitchCredentials
        ) -> dict[str, Any]:
            seen.append(credentials.app_token)
            if credentials.app_token == "revoked":
                raise ProviderError("auth_required")
            return {"data": []}

        provider = TwitchProvider(stored(store, ["replacement"]), request=request)
        self.assertEqual(provider.observe("creator").reason, "channel_unavailable")
        self.assertEqual(seen, ["revoked", "replacement"])

    def test_a_second_refusal_is_reported_not_retried_again(self) -> None:
        store = FakeStore({**PAIR, "app_token": "revoked"}, NOW + timedelta(days=10))
        calls: list[str] = []

        def request(
            endpoint: str, query: dict[str, str], credentials: TwitchCredentials
        ) -> dict[str, Any]:
            calls.append(credentials.app_token)
            raise ProviderError("auth_required")

        provider = TwitchProvider(stored(store, ["also-refused"]), request=request)
        self.assertEqual(provider.observe("creator").reason, "auth_required")
        self.assertEqual(calls, ["revoked", "also-refused"])


class CheckerTests(unittest.TestCase):
    def test_a_pass_returns_the_new_token_to_store(self) -> None:
        check = twitch_checker(
            request_token=lambda client_id, secret: ("token", 3600),
            helix=lambda endpoint, query, credentials: {"data": []},
            clock=lambda: NOW,
        )
        outcome = check(dict(PAIR))
        self.assertEqual(
            outcome.managed["app_token"], ManagedValue("token", NOW + timedelta(hours=1))
        )

    def test_failures_become_owner_sentences_without_the_secret(self) -> None:
        for reason, message in (
            ("auth_required", "Twitch refused this client ID and secret"),
            ("provider_unavailable", "Could not reach Twitch"),
            ("invalid_provider_response", "Twitch gave an unexpected answer"),
        ):

            def fail(client_id: str, secret: str, reason: str = reason) -> tuple[str, int]:
                raise ProviderError(reason)

            with self.assertRaises(SecretRefused) as raised:
                twitch_checker(request_token=fail)(dict(PAIR))
            self.assertEqual(str(raised.exception), message)
            self.assertNotIn("secret", str(raised.exception).replace("client ID and secret", ""))


if __name__ == "__main__":
    unittest.main()

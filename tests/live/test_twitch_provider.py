import io
import unittest
from types import SimpleNamespace
from typing import Any, Self
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from clip_factory.features.providers import twitch
from clip_factory.features.providers.contracts import ProviderError
from clip_factory.features.providers.twitch import TwitchCredentials, TwitchProvider, request_helix

CREDENTIALS = TwitchCredentials("client-id", "app-token")


class Response(io.BytesIO):
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class HelixRequestTests(unittest.TestCase):
    def call(self, outcome: Any) -> dict[str, Any]:
        def answer(request: Any, timeout: float) -> Response:
            self.request = request
            if isinstance(outcome, Exception):
                raise outcome
            return Response(outcome)

        with patch.object(twitch, "urlopen", side_effect=answer):
            return request_helix("users", {"login": "streamer"}, CREDENTIALS)

    def test_a_helix_call_sends_the_app_credentials(self) -> None:
        self.assertEqual(self.call(b'{"data": []}'), {"data": []})
        self.assertEqual(self.request.get_header("Client-id"), "client-id")
        self.assertEqual(self.request.get_header("Authorization"), "Bearer app-token")
        self.assertTrue(self.request.full_url.endswith("users?login=streamer"))

    def test_failures_map_to_provider_reasons(self) -> None:
        def http(code: int) -> HTTPError:
            return HTTPError("https://api.twitch.tv", code, "error", {}, io.BytesIO())  # type: ignore[arg-type]

        cases = [
            (http(401), "auth_required"),
            (http(403), "auth_required"),
            (http(429), "provider_rate_limited"),
            (http(500), "provider_unavailable"),
            (URLError("down"), "provider_unavailable"),
            (b"not json", "invalid_provider_response"),
            (b'{"data": {}}', "invalid_provider_response"),
            (b"x" * (twitch.MAXIMUM_HELIX_BYTES + 2), "provider_response_too_large"),
        ]
        for outcome, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ProviderError, reason):
                self.call(outcome)


class TwitchResolveTests(unittest.TestCase):
    def provider(
        self, *, live_id: str = "123", probed: dict[str, Any] | None = None
    ) -> TwitchProvider:
        def helix(
            endpoint: str, query: dict[str, str], credentials: TwitchCredentials
        ) -> dict[str, Any]:
            if endpoint == "users":
                return {"data": [{"id": "u1", "login": "streamer"}]}
            return {
                "data": [{"id": live_id, "user_id": "u1", "title": "GTA", "game_name": "GTA VI"}]
            }

        metadata = probed if probed is not None else {"id": "123", "is_live": True}
        return TwitchProvider(CREDENTIALS, helix, lambda url: SimpleNamespace(metadata=metadata))

    def test_a_live_broadcast_resolves_on_twitch_media_hosts(self) -> None:
        with patch.object(twitch, "select_media", return_value="media") as select:
            self.assertEqual(self.provider().resolve("streamer", "123"), "media")
        self.assertEqual(
            select.call_args.args[1:],
            ("123", "https://www.twitch.tv/streamer", twitch.TWITCH_MEDIA_DOMAINS),
        )

    def test_a_changed_or_ended_broadcast_is_refused(self) -> None:
        with self.assertRaisesRegex(ProviderError, "broadcast_changed_or_unavailable"):
            self.provider(live_id="999").resolve("streamer", "123")
        with self.assertRaisesRegex(ProviderError, "broadcast_changed_or_ended"):
            self.provider(probed={"id": "123", "is_live": False}).resolve("streamer", "123")
        with self.assertRaises(ValueError):
            self.provider().resolve("streamer", "abc")
        with self.assertRaises(ValueError):
            self.provider().resolve("Not A Login", "123")

    def test_observation_without_credentials_is_unknown_not_offline(self) -> None:
        self.assertEqual(TwitchProvider(None).observe("streamer").reason, "auth_required")


if __name__ == "__main__":
    unittest.main()

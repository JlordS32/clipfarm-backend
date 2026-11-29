import hashlib
import json
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2

from clip_factory.features.publishing import (
    OAuthClient,
    QuotaExceeded,
    ReconnectRequired,
    Refused,
    SessionExpired,
    TikTokPublisher,
    Unavailable,
    VideoMetadata,
)

CLIENT = OAuthClient("client-key", "client-secret", "own", "tiktok")
REDIRECT = "http://127.0.0.1:5173/oauth/tiktok/callback"
UPLOAD_URL = "https://open-upload.tiktokapis.com/video/?upload_id=1&upload_token=t"
SESSION = json.dumps({"publish_id": "p-1", "upload_url": UPLOAD_URL, "privacy": "SELF_ONLY"})
MEGABYTE = 1024 * 1024
OK = {"error": {"code": "ok", "message": ""}}


def answer(data: object = None, code: str = "ok", status: int = 200) -> httpx2.Response:
    return httpx2.Response(
        status, json={"data": data or {}, "error": {"code": code, "message": ""}}
    )


class TikTokPublisherTests(unittest.TestCase):
    def publisher(self, handler: Callable[[httpx2.Request], httpx2.Response]) -> TikTokPublisher:
        self.requests: list[httpx2.Request] = []

        def record(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            return handler(request)

        return TikTokPublisher(httpx2.MockTransport(record))

    def test_the_sign_in_link_uses_desktop_pkce_with_a_hex_challenge(self) -> None:
        url = self.publisher(lambda request: httpx2.Response(500)).connect_url(
            CLIENT, REDIRECT, "state-1", "verifier-1"
        )
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["client_key"], ["client-key"])
        self.assertEqual(query["code_challenge"], [hashlib.sha256(b"verifier-1").hexdigest()])
        self.assertIn("video.publish", query["scope"][0].split(","))

    def test_a_sign_in_connects_the_account_with_its_refresh_token(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/oauth/token/"):
                form = parse_qs(request.content.decode())
                self.assertEqual(form["code_verifier"], ["verifier-1"])
                return httpx2.Response(
                    200,
                    json={
                        "access_token": "access",
                        "refresh_token": "refresh",
                        "open_id": "open-1",
                        "scope": "user.info.basic,video.publish",
                        "expires_in": 7200,
                        "refresh_expires_in": 15552000,
                    },
                )
            return answer({"user": {"open_id": "open-1", "display_name": "Night Clips"}})

        [channel] = self.publisher(handle).complete(CLIENT, REDIRECT, "code-1", "verifier-1")
        self.assertEqual(
            (channel.provider, channel.channel_id, channel.title, channel.refresh_token),
            ("tiktok", "open-1", "Night Clips", "refresh"),
        )

    def test_a_sign_in_without_posting_permission_is_refused(self) -> None:
        publisher = self.publisher(
            lambda request: httpx2.Response(
                200, json={"access_token": "a", "refresh_token": "r", "scope": "user.info.basic"}
            )
        )
        with self.assertRaisesRegex(Refused, "post videos"):
            publisher.complete(CLIENT, REDIRECT, "code", "verifier")

    def test_a_refresh_returns_the_rotated_refresh_token(self) -> None:
        publisher = self.publisher(
            lambda request: httpx2.Response(
                200, json={"access_token": "a2", "refresh_token": "r2", "expires_in": 7200}
            )
        )
        token = publisher.access_token(CLIENT, "r1")
        self.assertEqual((token.value, token.refresh_token), ("a2", "r2"))
        with self.assertRaises(ReconnectRequired):
            self.publisher(
                lambda request: httpx2.Response(400, json={"error": "invalid_grant"})
            ).access_token(CLIENT, "r1")

    def test_chunks_follow_tiktoks_plan(self) -> None:
        publisher = self.publisher(lambda request: httpx2.Response(500))
        # A clip up to 64 MB goes in one request.
        self.assertEqual(publisher.chunk_length(0, 30 * MEGABYTE, 1), 30 * MEGABYTE)
        # Larger files go in 10 MB chunks, and the last one carries the remainder.
        size = 75 * MEGABYTE
        self.assertEqual(publisher.chunk_length(0, size, 1), 10 * MEGABYTE)
        self.assertEqual(publisher.chunk_length(60 * MEGABYTE, size, 1), 15 * MEGABYTE)

    def test_an_upload_asks_for_an_offered_privacy_and_declares_its_chunks(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/creator_info/query/"):
                return answer({"privacy_level_options": ["SELF_ONLY"], "comment_disabled": True})
            body = json.loads(request.content)
            self.assertEqual(body["post_info"]["privacy_level"], "SELF_ONLY")
            self.assertTrue(body["post_info"]["disable_comment"])
            self.assertEqual(body["post_info"]["title"], "A clean landing #gta")
            self.assertEqual(
                body["source_info"],
                {
                    "source": "FILE_UPLOAD",
                    "video_size": 10,
                    "chunk_size": 10,
                    "total_chunk_count": 1,
                },
            )
            return answer({"publish_id": "p-1", "upload_url": UPLOAD_URL})

        session = self.publisher(handle).start_upload(
            "token", 10, VideoMetadata(title="Heist", description="A clean landing #gta")
        )
        self.assertEqual(json.loads(session)["publish_id"], "p-1")

    def test_a_visibility_the_account_does_not_offer_is_refused_before_uploading(self) -> None:
        publisher = self.publisher(lambda request: answer({"privacy_level_options": ["SELF_ONLY"]}))
        with self.assertRaisesRegex(Refused, "doesn't offer"):
            publisher.start_upload("token", 10, VideoMetadata(title="Heist", visibility="public"))
        self.assertEqual(len(self.requests), 1)

    def test_tiktok_refusals_become_queue_decisions(self) -> None:
        def init_refusal(code: str, status: int) -> TikTokPublisher:
            def handle(request: httpx2.Request) -> httpx2.Response:
                if request.url.path.endswith("/creator_info/query/"):
                    return answer({"privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"]})
                return answer(code=code, status=status)

            return self.publisher(handle)

        metadata = VideoMetadata(title="Heist", visibility="public")
        with self.assertRaisesRegex(Refused, "Only me"):
            init_refusal("unaudited_client_can_only_post_to_private_accounts", 403).start_upload(
                "token", 10, metadata
            )
        with self.assertRaises(QuotaExceeded):
            init_refusal("spam_risk_too_many_posts", 403).start_upload("token", 10, metadata)

    def test_chunks_upload_until_tiktok_has_the_whole_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "clip.mp4"
            file.write_bytes(b"0123456789")
            answers = iter([httpx2.Response(206), httpx2.Response(201)])
            publisher = self.publisher(lambda request: next(answers))
            first = publisher.send_chunk("token", SESSION, file, 0, 4, 10)
            self.assertEqual((first.received_bytes, first.video_id), (4, None))
            self.assertEqual(self.requests[0].headers["Content-Range"], "bytes 0-3/10")
            last = publisher.send_chunk("token", SESSION, file, 4, 6, 10)
            self.assertEqual(last.video_id, "p-1")
            with self.assertRaises(SessionExpired):
                self.publisher(lambda request: httpx2.Response(403)).send_chunk(
                    "token", SESSION, file, 0, 10, 10
                )

    def test_resume_and_status_read_the_post(self) -> None:
        publisher = self.publisher(
            lambda request: answer({"status": "PROCESSING_UPLOAD", "uploaded_bytes": 4})
        )
        self.assertEqual(publisher.resume("token", SESSION, 10).received_bytes, 4)

        def complete(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/user/info/"):
                return answer({"user": {"username": "nightclips"}})
            return answer({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [123]})

        status = self.publisher(complete).status("token", "p-1")
        self.assertTrue(status.processed and status.published)
        self.assertEqual(status.url, "https://www.tiktok.com/@nightclips/video/123")
        failed = self.publisher(
            lambda request: answer({"status": "FAILED", "fail_reason": "duration_check"})
        ).status("token", "p-1")
        self.assertEqual(failed.failure, "duration_check")


class ReviewRegressionTests(unittest.TestCase):
    publisher = TikTokPublisherTests.publisher

    def test_a_busy_tiktok_is_not_a_reconnect(self) -> None:
        busy = self.publisher(
            lambda request: httpx2.Response(429, json={"error": "rate_limit_exceeded"})
        )
        with self.assertRaises(Unavailable):
            busy.access_token(CLIENT, "r1")

    def test_a_live_post_stays_published_when_its_username_cannot_be_read(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/user/info/"):
                return answer(code="invalid_param", status=400)
            return answer({"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [123]})

        status = self.publisher(handle).status("token", "p-1")
        self.assertEqual((status.published, status.url), (True, None))

    def test_resume_finishes_when_tiktok_already_holds_every_byte(self) -> None:
        publisher = self.publisher(
            lambda request: answer({"status": "PROCESSING_UPLOAD", "uploaded_bytes": 10})
        )
        self.assertEqual(publisher.resume("token", SESSION, 10).video_id, "p-1")

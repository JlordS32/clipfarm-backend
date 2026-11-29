import json
import tempfile
import unittest
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2

from clip_factory.features.publishing import (
    ChannelLimitReached,
    OAuthClient,
    QuotaExceeded,
    ReconnectRequired,
    Refused,
    SessionExpired,
    Unavailable,
    VideoMetadata,
    YouTubePublisher,
)

CLIENT = OAuthClient("123-abc.apps.googleusercontent.com", "client-secret", "clipfarm", "clipfarm")
SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=session-1"
REDIRECT = "http://127.0.0.1:5173/oauth/youtube/callback"


def error(status: int, reason: str) -> httpx2.Response:
    return httpx2.Response(status, json={"error": {"errors": [{"reason": reason}]}})


class YouTubePublisherTests(unittest.TestCase):
    def publisher(self, handler: Callable[[httpx2.Request], httpx2.Response]) -> YouTubePublisher:
        self.requests: list[httpx2.Request] = []

        def record(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            return handler(request)

        return YouTubePublisher(httpx2.MockTransport(record))

    def test_the_sign_in_link_asks_for_offline_upload_access_with_pkce(self) -> None:
        url = self.publisher(lambda request: httpx2.Response(500)).connect_url(
            CLIENT, REDIRECT, "state-1", "verifier-1"
        )
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["code_challenge_method"], ["S256"])
        # The base64url SHA-256 of the verifier, as RFC 7636 asks.
        self.assertEqual(query["code_challenge"], ["xTYRBLTDt1gS3-rw_3FBVafZ0iNg9bZYBbG8fRPvkEs"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertIn("youtube.upload", query["scope"][0])
        self.assertEqual(query["redirect_uri"], [REDIRECT])

    def test_completing_a_sign_in_reads_the_channel(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path == "/token":
                form = parse_qs(request.content.decode())
                self.assertEqual(form["code_verifier"], ["verifier-1"])
                return httpx2.Response(
                    200,
                    json={
                        "access_token": "access",
                        "refresh_token": "refresh",
                        "expires_in": 3599,
                        "refresh_token_expires_in": 604799,
                        "scope": "https://www.googleapis.com/auth/youtube.upload "
                        "https://www.googleapis.com/auth/youtube.readonly",
                    },
                )
            self.assertEqual(request.headers["Authorization"], "Bearer access")
            return httpx2.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "UC123",
                            "snippet": {
                                "title": "Night Clips",
                                "thumbnails": {"default": {"url": "https://yt3.example/a.jpg"}},
                            },
                        }
                    ]
                },
            )

        [channel] = self.publisher(handle).complete(CLIENT, REDIRECT, "code-1", "verifier-1")
        self.assertEqual(
            (channel.channel_id, channel.title, channel.refresh_token),
            ("UC123", "Night Clips", "refresh"),
        )
        # A Testing app's sign-in lasts 7 days, and Google says so.
        assert channel.sign_in_expires_at is not None
        self.assertAlmostEqual(
            (channel.sign_in_expires_at - datetime.now(UTC)).total_seconds(), 604799, delta=60
        )

    def test_a_sign_in_without_upload_permission_is_refused(self) -> None:
        publisher = self.publisher(
            lambda request: httpx2.Response(
                200,
                json={"access_token": "a", "refresh_token": "r", "scope": "openid"},
            )
        )
        with self.assertRaisesRegex(Refused, "upload videos"):
            publisher.complete(CLIENT, REDIRECT, "code", "verifier")

    def test_a_sign_in_without_read_permission_is_refused_plainly(self) -> None:
        publisher = self.publisher(
            lambda request: httpx2.Response(
                200,
                json={
                    "access_token": "a",
                    "refresh_token": "r",
                    "scope": "https://www.googleapis.com/auth/youtube.upload",
                },
            )
        )
        with self.assertRaisesRegex(Refused, "see your YouTube account"):
            publisher.complete(CLIENT, REDIRECT, "code", "verifier")

    def test_a_revoked_refresh_token_asks_for_a_reconnect(self) -> None:
        publisher = self.publisher(
            lambda request: httpx2.Response(400, json={"error": "invalid_grant"})
        )
        with self.assertRaises(ReconnectRequired):
            publisher.access_token(CLIENT, "refresh")

    def test_a_client_check_tells_a_real_client_from_a_wrong_one(self) -> None:
        self.publisher(
            lambda request: httpx2.Response(400, json={"error": "invalid_grant"})
        ).check_client(CLIENT.client_id, "secret")
        with self.assertRaisesRegex(Refused, "does not recognise"):
            self.publisher(
                lambda request: httpx2.Response(401, json={"error": "invalid_client"})
            ).check_client(CLIENT.client_id, "secret")
        with self.assertRaisesRegex(Refused, "ends with"):
            self.publisher(lambda request: httpx2.Response(500)).check_client("abc", "secret")

    def test_an_upload_session_starts_with_the_metadata(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            body = json.loads(request.content)
            self.assertEqual(body["status"]["privacyStatus"], "unlisted")
            self.assertFalse(body["status"]["selfDeclaredMadeForKids"])
            self.assertEqual(body["snippet"]["categoryId"], "20")
            self.assertEqual(request.headers["X-Upload-Content-Length"], "10")
            return httpx2.Response(200, headers={"Location": SESSION})

        session = self.publisher(handle).start_upload(
            "token", 10, VideoMetadata(title="Heist", visibility="unlisted")
        )
        self.assertEqual(session, SESSION)

    def test_chunks_report_the_bytes_youtube_holds_and_then_the_video(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "clip.mp4"
            file.write_bytes(b"0123456789")
            answers = iter(
                [
                    httpx2.Response(308, headers={"Range": "bytes=0-3"}),
                    httpx2.Response(200, json={"id": "video-1"}),
                ]
            )
            publisher = self.publisher(lambda request: next(answers))
            first = publisher.send_chunk("token", SESSION, file, 0, 4, 10)
            self.assertEqual(first.received_bytes, 4)
            self.assertEqual(self.requests[0].headers["Content-Range"], "bytes 0-3/10")
            last = publisher.send_chunk("token", SESSION, file, 4, 6, 10)
            self.assertEqual(last.video_id, "video-1")
            self.assertEqual(self.requests[1].headers["Content-Range"], "bytes 4-9/10")

    def test_resume_reads_progress_and_spots_an_expired_session(self) -> None:
        publisher = self.publisher(lambda request: httpx2.Response(308))
        self.assertEqual(publisher.resume("token", SESSION, 10).received_bytes, 0)
        self.assertEqual(self.requests[0].headers["Content-Range"], "bytes */10")
        with self.assertRaises(SessionExpired):
            self.publisher(lambda request: httpx2.Response(404)).resume("token", SESSION, 10)

    def test_provider_errors_become_queue_decisions(self) -> None:
        metadata = VideoMetadata(title="Heist")
        with self.assertRaises(QuotaExceeded):
            self.publisher(lambda request: error(403, "quotaExceeded")).start_upload(
                "t", 1, metadata
            )
        # The channel's own upload limit is not the project's quota.
        with self.assertRaises(ChannelLimitReached):
            self.publisher(lambda request: error(400, "uploadLimitExceeded")).start_upload(
                "t", 1, metadata
            )
        with self.assertRaises(Unavailable):
            self.publisher(lambda request: httpx2.Response(503)).start_upload("t", 1, metadata)
        with self.assertRaisesRegex(Refused, "title"):
            self.publisher(lambda request: error(400, "invalidTitle")).start_upload(
                "t", 1, metadata
            )

        def unreachable(request: httpx2.Request) -> httpx2.Response:
            raise httpx2.ConnectError("down")

        with self.assertRaises(Unavailable):
            self.publisher(unreachable).start_upload("t", 1, metadata)

    def test_status_reports_processing_privacy_and_rejection(self) -> None:
        def video(status: dict[str, str]) -> Callable[[httpx2.Request], httpx2.Response]:
            return lambda request: httpx2.Response(200, json={"items": [{"status": status}]})

        done = self.publisher(
            video({"uploadStatus": "processed", "privacyStatus": "private"})
        ).status("t", "v")
        self.assertEqual((done.processed, done.privacy, done.failure), (True, "private", None))
        rejected = self.publisher(
            video({"uploadStatus": "rejected", "rejectionReason": "duplicate"})
        ).status("t", "v")
        self.assertEqual(rejected.failure, "duplicate")


class VideoMetadataTests(unittest.TestCase):
    def test_youtube_limits_are_checked_before_queueing(self) -> None:
        with self.assertRaises(ValueError):
            VideoMetadata(title="a <b>")
        with self.assertRaises(ValueError):
            VideoMetadata(title="x" * 101)
        with self.assertRaises(ValueError):
            VideoMetadata(title="ok", tags=tuple(str(n) * 100 for n in range(6)))
        self.assertEqual(VideoMetadata(title=" ok ", tags=("a", "a", " ")).tags, ("a",))


if __name__ == "__main__":
    unittest.main()

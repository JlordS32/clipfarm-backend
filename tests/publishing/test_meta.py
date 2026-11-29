import json
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs

import httpx2

from clip_factory.features.publishing import (
    FacebookPublisher,
    InstagramPublisher,
    MetaSignIn,
    OAuthClient,
    OutcomeUnknown,
    QuotaExceeded,
    ReconnectRequired,
    Refused,
    SessionExpired,
    VideoMetadata,
)

CLIENT = OAuthClient("app-id", "app-secret", "own", "meta")
REDIRECT = "http://127.0.0.1:5173/oauth/meta/callback"
INSTAGRAM_TOKEN = json.dumps({"account": "ig-1", "token": "page-token"})
Handler = Callable[[httpx2.Request], httpx2.Response]


def graph_error(code: int, subcode: int | None = None, status: int = 400) -> httpx2.Response:
    return httpx2.Response(
        status, json={"error": {"code": code, "error_subcode": subcode, "message": "Nope"}}
    )


class Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []

    def transport(self, handler: Handler) -> httpx2.MockTransport:
        def record(request: httpx2.Request) -> httpx2.Response:
            self.requests.append(request)
            return handler(request)

        return httpx2.MockTransport(record)


class MetaSignInTests(unittest.TestCase):
    def test_one_sign_in_connects_each_page_and_its_instagram_account(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/oauth/access_token"):
                exchange = "fb_exchange_token" in str(request.url)
                return httpx2.Response(200, json={"access_token": "long" if exchange else "short"})
            # Tokens travel in a header, never in a URL a log could keep.
            self.assertNotIn("access_token", request.url.params)
            self.assertEqual(request.headers["Authorization"], "OAuth long")
            return httpx2.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "page-1",
                            "name": "Night Clips",
                            "access_token": "page-token",
                            "instagram_business_account": {"id": "ig-1", "username": "nightclips"},
                        },
                        {"id": "page-2", "name": "No token"},
                    ]
                },
            )

        channels = MetaSignIn(Recorder().transport(handle)).complete(CLIENT, REDIRECT, "code", "v")
        self.assertEqual(
            [(item.provider, item.channel_id, item.title) for item in channels],
            [("facebook", "page-1", "Night Clips"), ("instagram", "ig-1", "@nightclips")],
        )
        self.assertEqual(channels[0].refresh_token, "page-token")
        self.assertEqual(
            json.loads(channels[1].refresh_token), {"account": "ig-1", "token": "page-token"}
        )

    def test_a_sign_in_with_no_pages_is_refused(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/oauth/access_token"):
                return httpx2.Response(200, json={"access_token": "token"})
            return httpx2.Response(200, json={"data": []})

        with self.assertRaisesRegex(Refused, "no Pages"):
            MetaSignIn(Recorder().transport(handle)).complete(CLIENT, REDIRECT, "code", "v")

    def test_the_app_check_uses_an_app_token(self) -> None:
        recorder = Recorder()
        MetaSignIn(
            recorder.transport(lambda request: httpx2.Response(200, json={"access_token": "a"}))
        ).check_client("id", "secret")
        self.assertEqual(recorder.requests[0].url.params["grant_type"], "client_credentials")
        with self.assertRaises(Refused):
            MetaSignIn(Recorder().transport(lambda request: graph_error(1))).check_client("id", "s")


class FacebookPublisherTests(unittest.TestCase):
    def test_a_reel_is_started_uploaded_and_finished_with_its_caption(self) -> None:
        recorder = Recorder()

        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.host == "rupload.facebook.com":
                self.assertEqual(request.headers["Authorization"], "OAuth page-token")
                self.assertEqual(
                    (request.headers["offset"], request.headers["file_size"]), ("0", "10")
                )
                return httpx2.Response(200, json={"success": True})
            body = json.loads(request.content)
            if body["upload_phase"] == "start":
                return httpx2.Response(200, json={"video_id": "v-1", "upload_url": "x"})
            self.assertEqual((body["video_state"], body["description"]), ("PUBLISHED", "Caption"))
            return httpx2.Response(200, json={"success": True})

        publisher = FacebookPublisher(recorder.transport(handle))
        session = publisher.start_upload(
            "page-token",
            10,
            VideoMetadata(title="Heist", description="Caption", visibility="public"),
        )
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "clip.mp4"
            file.write_bytes(b"0123456789")
            self.assertEqual(publisher.chunk_length(0, 10, 4), 10)
            progress = publisher.send_chunk("page-token", session, file, 0, 10, 10)
        self.assertEqual(progress.video_id, "v-1")
        self.assertEqual(len(recorder.requests), 3)

    def test_resume_finishes_an_upload_that_stopped_before_publishing(self) -> None:
        recorder = Recorder()
        session = json.dumps({"video_id": "v-1", "title": "Heist", "description": "Caption"})

        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.method == "GET":
                return httpx2.Response(
                    200,
                    json={
                        "status": {
                            "video_status": "upload_complete",
                            "uploading_phase": {"bytes_transfered": 10},
                        }
                    },
                )
            return httpx2.Response(200, json={"success": True})

        progress = FacebookPublisher(recorder.transport(handle)).resume("page-token", session, 10)
        self.assertEqual(progress.video_id, "v-1")
        self.assertEqual(json.loads(recorder.requests[1].content)["upload_phase"], "finish")
        with self.assertRaises(SessionExpired):
            FacebookPublisher(
                Recorder().transport(
                    lambda request: httpx2.Response(200, json={"status": {"video_status": "error"}})
                )
            ).resume("page-token", session, 10)

    def test_status_reports_the_published_reel_and_its_link(self) -> None:
        publisher = FacebookPublisher(
            Recorder().transport(
                lambda request: httpx2.Response(
                    200,
                    json={
                        "status": {
                            "video_status": "ready",
                            "publishing_phase": {"publish_status": "published"},
                        }
                    },
                )
            )
        )
        status = publisher.status("page-token", "v-1")
        self.assertTrue(status.processed and status.published)
        self.assertEqual(status.url, "https://www.facebook.com/reel/v-1")

    def test_graph_errors_become_queue_decisions(self) -> None:
        metadata = VideoMetadata(title="Heist", visibility="public")
        with self.assertRaises(ReconnectRequired):
            FacebookPublisher(Recorder().transport(lambda request: graph_error(190))).start_upload(
                "t", 10, metadata
            )
        with self.assertRaisesRegex(Refused, "Nope"):
            FacebookPublisher(Recorder().transport(lambda request: graph_error(100))).start_upload(
                "t", 10, metadata
            )


class InstagramPublisherTests(unittest.TestCase):
    def test_a_reel_container_takes_the_file_on_metas_upload_host(self) -> None:
        recorder = Recorder()

        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.host == "rupload.facebook.com":
                self.assertTrue(request.url.path.endswith("/ig-api-upload/v27.0/c-1"))
                return httpx2.Response(200, json={"success": True})
            form = parse_qs(request.content.decode())
            self.assertEqual((form["media_type"], form["upload_type"]), (["REELS"], ["resumable"]))
            self.assertEqual(form["caption"], ["Caption"])
            self.assertTrue(request.url.path.endswith("/ig-1/media"))
            return httpx2.Response(200, json={"id": "c-1"})

        publisher = InstagramPublisher(recorder.transport(handle))
        session = publisher.start_upload(
            INSTAGRAM_TOKEN,
            10,
            VideoMetadata(title="Heist", description="Caption", visibility="public"),
        )
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "clip.mp4"
            file.write_bytes(b"0123456789")
            progress = publisher.send_chunk(INSTAGRAM_TOKEN, session, file, 0, 10, 10)
        self.assertEqual(progress.video_id, "c-1")

    def test_a_ready_container_is_published_once_and_its_link_kept(self) -> None:
        recorder = Recorder()

        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/c-1"):
                return httpx2.Response(200, json={"status_code": "FINISHED"})
            if request.url.path.endswith("/media_publish"):
                return httpx2.Response(200, json={"id": "m-1"})
            return httpx2.Response(200, json={"permalink": "https://www.instagram.com/reel/abc/"})

        status = InstagramPublisher(recorder.transport(handle)).status(INSTAGRAM_TOKEN, "c-1")
        self.assertEqual(
            (status.video_id, status.url), ("m-1", "https://www.instagram.com/reel/abc/")
        )
        waiting = InstagramPublisher(
            Recorder().transport(
                lambda request: httpx2.Response(200, json={"status_code": "IN_PROGRESS"})
            )
        ).status(INSTAGRAM_TOKEN, "c-1")
        self.assertEqual((waiting.processed, waiting.published), (False, False))

    def test_the_publishing_limit_pauses_the_account(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/c-1"):
                return httpx2.Response(200, json={"status_code": "FINISHED"})
            return graph_error(9, 2207042, status=403)

        with self.assertRaises(QuotaExceeded):
            InstagramPublisher(Recorder().transport(handle)).status(INSTAGRAM_TOKEN, "c-1")


class ReviewRegressionTests(unittest.TestCase):
    def test_a_lost_publish_answer_is_handed_to_the_owner_not_retried(self) -> None:
        def handle(request: httpx2.Request) -> httpx2.Response:
            if request.url.path.endswith("/c-1"):
                return httpx2.Response(200, json={"status_code": "FINISHED"})
            return httpx2.Response(503)

        with self.assertRaises(OutcomeUnknown):
            InstagramPublisher(Recorder().transport(handle)).status(INSTAGRAM_TOKEN, "c-1")

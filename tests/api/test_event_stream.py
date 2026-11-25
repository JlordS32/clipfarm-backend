import asyncio
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from clip_factory.features.api import OwnerBoundary
from clip_factory.features.events import register_event_stream_routes
from clip_factory.features.events.feed import Change, ChangeFeed
from clip_factory.features.jobs import record_event
from clip_factory.infrastructure.concurrency import ConcurrencyLimitReached
from tests.support.postgres import IsolatedSchema, requires_postgres

TEST_TOKEN = "owner-token-for-test-environment-only"


class EventStreamRouteTests(unittest.TestCase):
    def create_client(self) -> TestClient:
        app = FastAPI()
        app.add_middleware(OwnerBoundary, token=TEST_TOKEN, upload_limit_bytes=1024)
        register_event_stream_routes(app, unittest.mock.Mock())
        return TestClient(app)

    def test_authentication_and_cursor_bounds(self) -> None:
        with self.create_client() as client:
            self.assertEqual(client.get("/v1/events/stream").status_code, 401)
            response = client.get(
                "/v1/events/stream?after=9223372036854775808",
                headers={"Authorization": f"Bearer {TEST_TOKEN}"},
            )
            self.assertEqual(response.status_code, 422)

    def test_public_paths_refuse_large_bodies_before_routing(self) -> None:
        with self.create_client() as client:
            response = client.post("/health/live", content=b"x" * (64 * 1024 + 1))
            self.assertEqual(response.status_code, 413)
            self.assertEqual(client.post("/health/live", content=b"x").status_code, 404)

    def test_open_stream_ends_when_the_api_shuts_down(self) -> None:
        from clip_factory.features.events import routes

        async def drain() -> list[str]:
            return [frame async for frame in routes.stream_frames(feed, 3)]

        feed = unittest.mock.Mock(after=unittest.mock.Mock(return_value=[]))
        routes.stop_event_streams()
        try:
            frames = asyncio.run(asyncio.wait_for(drain(), timeout=2))
        finally:
            routes._shutting_down.clear()
        self.assertEqual(len(frames), 1)
        self.assertIn("event: ready", frames[0])
        feed.after.assert_not_called()

    def test_streams_over_the_cap_are_told_to_retry(self) -> None:
        with (
            self.create_client() as client,
            patch(
                "clip_factory.features.events.routes.ConcurrencyLimit.acquire",
                side_effect=ConcurrencyLimitReached("full"),
            ),
        ):
            response = client.get(
                "/v1/events/stream?after=1", headers={"Authorization": f"Bearer {TEST_TOKEN}"}
            )
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.headers["Retry-After"], "5")

    def test_previous_token_is_accepted_during_rotation(self) -> None:
        previous = "previous-owner-token-for-test-only"
        app = FastAPI()
        app.add_middleware(
            OwnerBoundary, token=TEST_TOKEN, previous_token=previous, upload_limit_bytes=1024
        )
        register_event_stream_routes(app, unittest.mock.Mock())
        with TestClient(app) as client:
            for token in (TEST_TOKEN, previous):
                response = client.get(
                    "/v1/events/stream?after=-1", headers={"Authorization": f"Bearer {token}"}
                )
                self.assertEqual(response.status_code, 422)
            wrong = client.get("/v1/events/stream", headers={"Authorization": "Bearer " + "x" * 40})
            self.assertEqual(wrong.status_code, 401)
        with self.assertRaises(ValueError):
            OwnerBoundary(
                unittest.mock.Mock(),
                token=TEST_TOKEN,
                previous_token=TEST_TOKEN,
                upload_limit_bytes=1,
            )

    def test_reconnect_prefers_last_event_id_and_replays_changes(self) -> None:
        with (
            self.create_client() as client,
            patch(
                "clip_factory.features.events.routes.ChangeFeed.after",
                return_value=[Change(9, {"kind": "scan_updated", "scan_id": "example"})],
            ) as read,
            patch("clip_factory.features.events.routes.monotonic", side_effect=[0, 0, 0, 60]),
        ):
            response = client.get(
                "/v1/events/stream?after=2",
                headers={"Authorization": f"Bearer {TEST_TOKEN}", "Last-Event-ID": "8"},
            )
        read.assert_called_once_with(8)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        self.assertIn('id: 8\nevent: ready\ndata: {"cursor":8}\n\n', response.text)
        self.assertIn(
            'id: 9\nevent: change\ndata: {"kind":"scan_updated","scan_id":"example"}', response.text
        )

    def test_first_connection_starts_at_current_tail(self) -> None:
        with (
            self.create_client() as client,
            patch("clip_factory.features.events.routes.ChangeFeed.tail", return_value=19),
            patch("clip_factory.features.events.routes.CONNECTION_LIFETIME_SECONDS", 0),
        ):
            response = client.get(
                "/v1/events/stream", headers={"Authorization": f"Bearer {TEST_TOKEN}"}
            )
        self.assertIn('id: 19\nevent: ready\ndata: {"cursor":19}', response.text)

    def test_idle_heartbeat_does_not_advance_the_cursor(self) -> None:
        with (
            self.create_client() as client,
            patch("clip_factory.features.events.routes.ChangeFeed.after", return_value=[]),
            patch("clip_factory.features.events.routes.POLL_SECONDS", 0),
            patch("clip_factory.features.events.routes.monotonic", side_effect=[0, 0, 15, 15, 60]),
        ):
            response = client.get(
                "/v1/events/stream?after=7", headers={"Authorization": f"Bearer {TEST_TOKEN}"}
            )
        self.assertTrue(response.text.endswith(": heartbeat\n\n"))
        self.assertEqual(response.text.count("id: "), 1)


@requires_postgres
class DurableChangeFeedTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("stream_test")
        self.addCleanup(schema.close)
        self.db = schema.db
        self.feed = ChangeFeed(self.db)

    def test_commit_order_does_not_lose_an_earlier_activity_id(self) -> None:
        with self.db.connection() as earlier:
            record_event(earlier, None, "earlier_insert")
            with self.db.connection() as later:
                record_event(later, None, "earlier_commit")
            [first] = self.feed.after(0)
            self.assertEqual(first.payload["kind"], "earlier_commit")
        [second] = self.feed.after(first.cursor)
        self.assertEqual(second.payload["kind"], "earlier_insert")
        self.assertLess(second.payload["event_id"], first.payload["event_id"])
        self.assertGreater(second.cursor, first.cursor)
        self.assertEqual(self.feed.tail(), second.cursor)

    def test_rollback_does_not_publish_activity(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "test rollback"), self.db.connection() as conn:
            record_event(conn, None, "uncommitted_change")
            raise RuntimeError("test rollback")
        self.assertEqual(self.feed.after(0), [])

    def test_scan_progress_and_pick_changes_publish_without_sensitive_data(self) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,detector,max_candidates) "
                "VALUES('scan','key','https://example.com/recording','model','{}',10)"
            )
            conn.execute(
                "INSERT INTO scan_candidates(scan_id,start_ms,end_ms,anchor_ms,strength,"
                "evidence,preview_url) VALUES('scan',0,2000,1000,1,'{}','https://example.com/')"
            )
            conn.execute("UPDATE recording_scans SET scanned_through_ms=30000 WHERE id='scan'")
            conn.execute("UPDATE scan_candidates SET state='requested' WHERE scan_id='scan'")
            record_event(conn, None, "scan_finished", {"scan_id": "scan", "private": "opaque"})
        changes = [change.payload for change in self.feed.after(0)]
        self.assertEqual(changes[0], {"kind": "scan_updated", "scan_id": "scan"})
        self.assertEqual(
            changes[1], {"kind": "scan_candidate_updated", "scan_id": "scan", "candidate_id": 1}
        )
        self.assertEqual(changes[2], {"kind": "scan_finished", "scan_id": "scan", "event_id": 1})

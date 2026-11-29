import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.app.api import create_app
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.jobs import JobQueue, QueuePolicy
from clip_factory.features.providers import ChannelIdentity, ProbeResult, resolve_channel_link
from clip_factory.features.providers.recorded import recording_channel
from clip_factory.features.streamers import WatchConfig, profile_name_key
from clip_factory.features.streamers.contracts import ObserverPolicy
from clip_factory.features.streamers.profiles import ensure_profile
from clip_factory.features.streamers.watches import upsert_watch

TEST_TOKEN = "profile-owner-token-" + "x" * 32
RECORDING_URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"
CHANNEL_ID = "UC" + "a" * 22
CHANNEL_AVATAR = "https://yt3.googleusercontent.com/creator=s88"
CUSTOM_AVATAR = (
    "data:image/webp;base64,UklGRmYAAABXRUJQVlA4IFoAAACwAgCdASoDAAMAAoBCJbACdLoB+ADXAL4ABZtGj0"
    "AA/rI4/xwMEXr0VpUKzj/ijQ8sN3u9W2DKDosDm9/8NeGR/P/T/j+/LsPEOj8HJiopHUwfX/Bv+soAAAA="
)


class ProfileContractTests(unittest.TestCase):
    def test_name_key_collapses_case_and_space(self) -> None:
        self.assertEqual(profile_name_key("  Kai   Cenat "), "kai cenat")

    def test_recording_channel_prefers_youtube_uc_id(self) -> None:
        channel = "UC" + ("a" * 22)
        self.assertEqual(
            recording_channel(RECORDING_URL, {"channel_id": channel, "channel": "@Display"}),
            ("youtube", channel),
        )

    def test_recording_channel_accepts_twitch_login(self) -> None:
        self.assertEqual(
            recording_channel(
                "https://www.twitch.tv/videos/123456789",
                {"uploader_id": "KaiCenat", "channel": "KaiCenat"},
            ),
            ("twitch", "kaicenat"),
        )

    def test_youtube_video_lookup_probes_channel_for_avatar(self) -> None:
        probe_urls: list[str] = []
        expected_channel_url = f"https://www.youtube.com/channel/{CHANNEL_ID}"

        def probe(url: str) -> ProbeResult:
            probe_urls.append(url)
            if url == RECORDING_URL:
                return ProbeResult({"id": "iatsOnNoLiI", "channel_id": CHANNEL_ID})
            return ProbeResult(
                {
                    "channel_id": CHANNEL_ID,
                    "channel": "Creator",
                    "uploader_id": "@creator",
                    "thumbnails": [
                        {"url": "https://yt3.googleusercontent.com/banner", "preference": -10},
                        {"url": "https://i.ytimg.com/video.jpg"},
                        {"url": CHANNEL_AVATAR},
                    ],
                }
            )

        identity = resolve_channel_link(RECORDING_URL, probe=probe)
        self.assertEqual(
            identity, ChannelIdentity("youtube", CHANNEL_ID, "@creator", "Creator", CHANNEL_AVATAR)
        )
        self.assertEqual(probe_urls, [RECORDING_URL, expected_channel_url])

    def test_channel_lookup_rejects_non_provider_and_credential_links_before_probe(self) -> None:
        def probe(url: str) -> ProbeResult:
            self.fail("Unexpected metadata request")

        for url in ("https://example.org/@creator", "https://name@www.youtube.com/@creator"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                resolve_channel_link(url, probe=probe)


@requires_postgres
class StreamerProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.isolated = IsolatedSchema("profile_test")
        cls.db = cls.isolated.db
        cls.temporary = tempfile.TemporaryDirectory()
        root = Path(cls.temporary.name)
        cls.settings = ServiceSettings(
            database_url=cls.isolated.dsn,
            api_token=TEST_TOKEN,
            artifact_root=root / "artifacts",
            work_root=root / "work",
        )
        cls.client = TestClient(create_app(cls.settings, cls.db), raise_server_exceptions=False)
        cls.client.__enter__()
        cls.headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.client.__exit__(None, None, None)
        cls.isolated.close()
        cls.temporary.cleanup()

    def setUp(self) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "TRUNCATE watched_channels, recording_scans, scan_candidates, runs, "
                "jobs, streams, events, dashboard_changes, streamer_channels, streamer_profiles CASCADE"
            )

    def test_watch_upsert_creates_channel_profile(self) -> None:
        watch = upsert_watch(
            self.db,
            WatchConfig(
                provider="youtube",
                channel_id="@kai",
                creator="Kai Cenat",
                model="test-model",
            ),
            ObserverPolicy(),
        )
        self.assertIsNotNone(watch["profile_id"])
        listed = self.client.get("/v1/streamers", headers=self.headers)
        self.assertEqual(listed.status_code, 200, listed.text)
        rows = listed.json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Kai Cenat")
        self.assertEqual(rows[0]["channel_id"], "@kai")
        self.assertEqual(rows[0]["watch_count"], 1)

    def test_same_creator_name_reuses_profile_then_merge_moves_links(self) -> None:
        with self.db.connection() as connection:
            first = ensure_profile(connection, name="Kai Cenat")
            second = ensure_profile(connection, name="kai  cenat")
            other = ensure_profile(
                connection, name="Other", provider="youtube", channel_id="@other"
            )
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        renamed = self.client.post(
            f"/v1/streamers/{first}",
            headers=self.headers,
            json={"name": "Kai", "notes": "GTA"},
        )
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(renamed.json()["name"], "Kai")
        self.assertEqual(renamed.json()["notes"], "GTA")
        merged = self.client.post(
            "/v1/streamers/merge",
            headers=self.headers,
            json={"source_id": other, "target_id": first},
        )
        self.assertEqual(merged.status_code, 200, merged.text)
        self.assertEqual(merged.json()["id"], first)
        self.assertEqual(merged.json()["channel_id"], "@other")
        missing = self.client.get(f"/v1/streamers/{other}", headers=self.headers)
        self.assertEqual(missing.status_code, 404)
        conflict = self.client.post(
            "/v1/streamers/merge",
            headers=self.headers,
            json={"source_id": first, "target_id": first},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_watch_handle_resolves_to_stable_channel_and_survives_merge(self) -> None:
        watch = WatchConfig(
            provider="youtube", channel_id="@creator", creator="Creator", model="test-model"
        )
        source = upsert_watch(self.db, watch, ObserverPolicy())["profile_id"]
        with self.db.connection() as connection:
            found = ensure_profile(
                connection,
                name="Uploader",
                identity=ChannelIdentity("youtube", CHANNEL_ID, "@creator"),
            )
            target = ensure_profile(
                connection, name="Target", provider="twitch", channel_id="target"
            )
        self.assertEqual(found, source)
        detail = self.client.get(f"/v1/streamers/{source}", headers=self.headers).json()
        self.assertEqual([row["channel_id"] for row in detail["channels"]], [CHANNEL_ID])
        merged = self.client.post(
            "/v1/streamers/merge",
            headers=self.headers,
            json={"source_id": source, "target_id": target},
        )
        self.assertEqual(merged.status_code, 200, merged.text)
        self.assertEqual(merged.json()["channel_count"], 2)
        self.assertEqual(upsert_watch(self.db, watch, ObserverPolicy())["profile_id"], target)
        with self.db.connection() as connection:
            self.assertEqual(
                ensure_profile(
                    connection,
                    name="Uploader",
                    identity=ChannelIdentity("youtube", CHANNEL_ID, "@creator"),
                ),
                target,
            )

    def test_owner_adds_a_streamer_from_a_channel_link(self) -> None:
        identity = ChannelIdentity("youtube", CHANNEL_ID, "@creator", "Creator", CHANNEL_AVATAR)
        with patch(
            "clip_factory.features.streamers.routes.resolve_channel_link", return_value=identity
        ):
            created = self.client.post(
                "/v1/streamers", headers=self.headers, json={"url": RECORDING_URL}
            )
            renamed = self.client.post(
                "/v1/streamers",
                headers=self.headers,
                json={"url": RECORDING_URL, "name": "  Someone else "},
            )
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(
            (created.json()["name"], created.json()["avatar_url"]), ("Creator", CHANNEL_AVATAR)
        )
        # The same channel cannot start a second streamer.
        self.assertEqual(renamed.status_code, 409)
        self.assertIn("already belongs to Creator", renamed.json()["detail"])
        details = self.client.get(
            f"/v1/streamers/{created.json()['id']}", headers=self.headers
        ).json()
        self.assertEqual([channel["channel_id"] for channel in details["channels"]], [CHANNEL_ID])
        with patch(
            "clip_factory.features.streamers.routes.resolve_channel_link",
            return_value=ChannelIdentity("twitch", "creator"),
        ):
            named = self.client.post(
                "/v1/streamers",
                headers=self.headers,
                json={"url": "https://www.twitch.tv/creator", "name": " Twitch Creator "},
            )
        self.assertEqual(named.json()["name"], "Twitch Creator")
        invalid = self.client.post(
            "/v1/streamers", headers=self.headers, json={"url": "https://example.com/x"}
        )
        self.assertEqual(invalid.status_code, 422)

    def test_edit_channel_and_override_avatar_then_reset_to_detected_icon(self) -> None:
        with self.db.connection() as connection:
            owner = ensure_profile(connection, name="Creator")
        root = f"/v1/streamers/{owner}"
        with patch(
            "clip_factory.features.streamers.routes.resolve_channel_link",
            return_value=ChannelIdentity(
                "youtube", CHANNEL_ID, "@creator", "Creator", CHANNEL_AVATAR
            ),
        ):
            linked = self.client.post(
                f"{root}/channels", headers=self.headers, json={"url": RECORDING_URL}
            )
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertEqual(linked.json()["avatar_url"], CHANNEL_AVATAR)
        uploaded = self.client.post(
            f"{root}/avatar", headers=self.headers, json={"avatar": CUSTOM_AVATAR}
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        self.assertTrue(uploaded.json()["has_custom_avatar"])
        self.assertEqual(
            self.client.get("/v1/streamers", headers=self.headers).json()[0]["avatar_url"],
            CUSTOM_AVATAR,
        )
        reset = self.client.post(f"{root}/avatar", headers=self.headers, json={"avatar": None})
        self.assertEqual(reset.json()["avatar_url"], CHANNEL_AVATAR)
        self.assertFalse(reset.json()["has_custom_avatar"])
        details = self.client.get(root, headers=self.headers).json()
        replaced = self.client.post(
            f"{root}/channels",
            headers=self.headers,
            json={
                "url": "https://www.twitch.tv/creator",
                "replace_id": details["channels"][0]["id"],
            },
        )
        self.assertEqual(replaced.status_code, 200, replaced.text)
        self.assertEqual(replaced.json()["channel_id"], "creator")
        with self.db.connection() as connection:
            self.assertIsNone(
                ensure_profile(
                    connection,
                    name="Creator",
                    identity=ChannelIdentity("youtube", CHANNEL_ID, "@creator"),
                )
            )
        details = self.client.get(root, headers=self.headers).json()
        removed = self.client.delete(
            f"{root}/channels/{details['channels'][0]['id']}", headers=self.headers
        )
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json()["channel_count"], 0)

    def test_clearing_notes_does_not_rename_profile(self) -> None:
        with self.db.connection() as connection:
            profile_id = ensure_profile(connection, name="Preserve me")
        path = f"/v1/streamers/{profile_id}"
        self.assertEqual(
            self.client.post(path, headers=self.headers, json={"notes": "Test"}).status_code,
            200,
        )
        cleared = self.client.post(path, headers=self.headers, json={"notes": None})
        self.assertEqual(cleared.status_code, 200, cleared.text)
        self.assertIsNone(cleared.json()["notes"])
        self.assertEqual(cleared.json()["name"], "Preserve me")

    def test_explicitly_linking_recycled_handle_preserves_both_stable_channels(self) -> None:
        other_channel = "UC" + "b" * 22
        with self.db.connection() as connection:
            former = ensure_profile(
                connection,
                name="Former",
                identity=ChannelIdentity("youtube", CHANNEL_ID, "@creator"),
            )
            current = ensure_profile(connection, name="Current")
        with patch(
            "clip_factory.features.streamers.routes.resolve_channel_link",
            return_value=ChannelIdentity("youtube", other_channel, "@creator"),
        ):
            linked = self.client.post(
                f"/v1/streamers/{current}/channels",
                headers=self.headers,
                json={"url": "https://www.youtube.com/@creator"},
            )
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertEqual(linked.json()["channel_id"], other_channel)
        self.assertEqual(
            self.client.get(f"/v1/streamers/{former}", headers=self.headers).json()["channel_id"],
            CHANNEL_ID,
        )

    def test_run_picked_after_assignment_uses_current_profile_and_can_be_detached(self) -> None:
        with self.db.connection() as connection:
            first = ensure_profile(connection, name="First")
            second = ensure_profile(connection, name="Second")
            connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,creator,profile_id,"
                "detector,max_candidates) VALUES('current-scan','current-scan',%s,'test','First',%s,'{}',3)",
                (RECORDING_URL, first),
            )
        path = "/v1/scans/current-scan/streamer"
        self.assertEqual(self.client.post(path, headers=self.headers, json={}).status_code, 422)
        self.assertEqual(
            self.client.post(path, headers=self.headers, json={"profile_id": second}).status_code,
            200,
        )
        queue = JobQueue(self.db, QueuePolicy())
        origin = {"scan_id": "current-scan", "candidate_id": 1}
        run = queue.submit(
            "source",
            {"origin": origin, "profile_id": first},
            {},
            "test",
            "run",
        )
        self.assertEqual(run["profile_id"], second)
        detached = self.client.post(path, headers=self.headers, json={"profile_id": None})
        self.assertEqual(detached.status_code, 200, detached.text)
        after = queue.get_run(str(run["id"]))
        assert after is not None
        self.assertIsNone(after["profile_id"])
        self.assertNotIn("profile_id", after["source_metadata"])

    def test_scan_and_job_lists_filter_by_profile(self) -> None:
        with self.db.connection() as connection:
            kai = ensure_profile(connection, name="Kai")
            other = ensure_profile(connection, name="Other")
            connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,creator,profile_id,"
                "detector,max_candidates) VALUES(%s,%s,%s,%s,%s,%s,'{}',3)",
                (str(uuid4()), "scan-kai", RECORDING_URL, "test-model", "Kai", kai),
            )
            connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,creator,profile_id,"
                "detector,max_candidates) VALUES(%s,%s,%s,%s,%s,%s,'{}',3)",
                (str(uuid4()), "scan-other", RECORDING_URL, "test-model", "Other", other),
            )
            connection.execute("INSERT INTO streams(stream_key) VALUES('kai')")
            connection.execute(
                "INSERT INTO runs(id,idempotency_key,source_id,source_metadata,snapshot,"
                "stream_key,profile_id) VALUES(%s,%s,%s,'{}','{}','kai',%s)",
                (str(uuid4()), "run-kai", "a" * 64, kai),
            )
        scans = self.client.get("/v1/scans", headers=self.headers, params={"profile_id": kai})
        self.assertEqual(scans.status_code, 200, scans.text)
        self.assertEqual([row["creator"] for row in scans.json()], ["Kai"])
        jobs = self.client.get("/v1/jobs", headers=self.headers, params={"profile_id": kai})
        self.assertEqual(jobs.status_code, 200, jobs.text)
        self.assertEqual(len(jobs.json()), 1)
        clips = self.client.get("/v1/clips", headers=self.headers, params={"profile_id": kai})
        self.assertEqual(clips.status_code, 200, clips.text)
        self.assertEqual(clips.json(), [])
        unknown = self.client.get("/v1/streamers/missing", headers=self.headers)
        self.assertEqual(unknown.status_code, 404)
        attached = self.client.post(
            f"/v1/scans/{scans.json()[0]['id']}/streamer",
            headers=self.headers,
            json={"profile_id": other},
        )
        self.assertEqual(attached.status_code, 200, attached.text)
        self.assertEqual(attached.json()["profile_id"], other)
        moved = self.client.get("/v1/scans", headers=self.headers, params={"profile_id": other})
        self.assertEqual({row["creator"] for row in moved.json()}, {"Kai", "Other"})

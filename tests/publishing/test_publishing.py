import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from credentials.test_secret_store import MemorySource
from psycopg.types.json import Jsonb
from support.postgres import IsolatedSchema, requires_postgres

from clip_factory.features.credentials import SecretStore
from clip_factory.features.publishing import (
    ChannelDefaults,
    ChannelLimitReached,
    OAuthClient,
    PublicationRunner,
    PublishingService,
    PublishingStore,
    QuotaExceeded,
    ReconnectRequired,
    SessionExpired,
    Unavailable,
    VideoMetadata,
    quota_day,
)
from clip_factory.features.publishing.contracts import (
    AccessToken,
    ConnectedChannel,
    UploadProgress,
    VideoStatus,
)

CLIENT = OAuthClient("id.apps.googleusercontent.com", "secret", "clipfarm", "clipfarm")
REDIRECT = "http://127.0.0.1:5173/oauth/youtube/callback"
ARTIFACT = "a" * 64
CLIP_BYTES = b"x" * 10


class FakePublisher:
    """YouTube as a script: each upload call answers from a list the test controls."""

    label = "YouTube"

    def __init__(self) -> None:
        self.started: list[VideoMetadata] = []
        self.chunks: list[tuple[int, int]] = []
        self.chunk_answers: list[UploadProgress | Exception] = []
        self.resume_answers: list[UploadProgress | Exception] = []
        self.start_error: Exception | None = None
        self.token_error: Exception | None = None
        self.video = VideoStatus(processed=True, privacy="private")
        self.revoked: list[str] = []
        self.channel = ConnectedChannel("UC1", "Night Clips", None, "refresh-1")

    def connect_url(self, client: OAuthClient, redirect_uri: str, state: str, verifier: str) -> str:
        return f"https://accounts.example/auth?state={state}"

    def complete(
        self, client: OAuthClient, redirect_uri: str, code: str, verifier: str
    ) -> list[ConnectedChannel]:
        self.verifier = verifier
        return [self.channel]

    def access_token(self, client: OAuthClient, refresh_token: str) -> AccessToken:
        if self.token_error:
            raise self.token_error
        return AccessToken("access", datetime.now(UTC) + timedelta(hours=1))

    def start_upload(self, token: str, size_bytes: int, metadata: VideoMetadata) -> str:
        if self.start_error:
            raise self.start_error
        self.started.append(metadata)
        return f"https://upload.example/session-{len(self.started)}"

    def chunk_length(self, start: int, size_bytes: int, preferred: int) -> int:
        return min(preferred, size_bytes - start)

    def send_chunk(
        self, token: str, session: str, file: Path, start: int, length: int, size_bytes: int
    ) -> UploadProgress:
        self.chunks.append((start, start + length))
        answer = self.chunk_answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def resume(self, token: str, session: str, size_bytes: int) -> UploadProgress:
        answer = self.resume_answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def status(self, token: str, video_id: str) -> VideoStatus:
        return self.video

    def revoke(self, client: OAuthClient, refresh_token: str) -> None:
        self.revoked.append(refresh_token)

    def check_client(self, client_id: str, client_secret: str) -> None:
        pass


class Crash(Exception):
    """Stands in for the publisher process dying mid-upload."""


@requires_postgres
class PublishingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.isolated = IsolatedSchema("publishing_test")
        self.db = self.isolated.db
        self.secrets = SecretStore(self.db, lambda: MemorySource())
        source = MemorySource()
        self.secrets = SecretStore(self.db, lambda: source)
        self.store = PublishingStore(self.db)
        self.youtube = FakePublisher()
        self.service = PublishingService(
            self.store,
            self.secrets,
            {"youtube": self.youtube},
            {"youtube": self.youtube},
            lambda provider, mode: CLIENT,
            lambda: 100,
        )
        self.folder = tempfile.TemporaryDirectory()
        self.clip = Path(self.folder.name) / "clip.mp4"
        self.clip.write_bytes(CLIP_BYTES)
        self.revision = self.make_clip("run-1")

    def tearDown(self) -> None:
        self.folder.cleanup()
        self.isolated.close()

    def make_clip(self, run_id: str, approved: bool = True) -> int:
        with self.db.connection() as connection:
            connection.execute("INSERT INTO streams(stream_key) VALUES('s') ON CONFLICT DO NOTHING")
            connection.execute(
                "INSERT INTO artifacts(id,size_bytes,kind) VALUES(%s,10,'video') ON CONFLICT DO NOTHING",
                (ARTIFACT,),
            )
            connection.execute(
                "INSERT INTO runs(id,idempotency_key,source_id,source_metadata,snapshot,stream_key,state) "
                "VALUES(%s,%s,%s,%s,'{}','s','succeeded')",
                (
                    run_id,
                    run_id,
                    run_id,
                    Jsonb(
                        {"credit": {"creator": "Behzinga", "original_url": "https://twitch.tv/v/1"}}
                    ),
                ),
            )
            row = connection.execute(
                "INSERT INTO clip_revisions(run_id,revision,artifact_id,decision,technical) "
                "VALUES(%s,1,%s,%s,'{}') RETURNING id",
                (run_id, ARTIFACT, Jsonb({"title": "The heist goes wrong"})),
            ).fetchone()
            assert row is not None
            connection.execute(
                "UPDATE runs SET current_revision_id=%s,approved_revision_id=%s WHERE id=%s",
                (row["id"], row["id"] if approved else None, run_id),
            )
        return int(row["id"])

    def connect(self) -> int:
        url = self.service.connect("clipfarm", REDIRECT)["url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        return int(self.service.complete("code", state)["channels"][0]["id"])

    def runner(self, chunk_bytes: int = 4) -> PublicationRunner:
        return PublicationRunner(
            self.store,
            self.secrets,
            {"youtube": self.youtube},
            lambda provider, mode: CLIENT,
            lambda artifact: self.clip,
            100,
            chunk_bytes=chunk_bytes,
        )

    def queue(self, channel_id: int, **overrides: Any) -> dict[str, Any]:
        arguments: dict[str, Any] = {
            "run_id": "run-1",
            "revision_id": self.revision,
            "channel_id": channel_id,
            "metadata": {"title": "The heist", "description": "GTA RP", "visibility": "public"},
            "idempotency_key": "request-1",
            "allow_other_channel": False,
            **overrides,
        }
        return self.service.queue(**arguments)

    def make_due(self, publication_id: int) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET available_at=now(),lease_until=NULL WHERE id=%s",
                (publication_id,),
            )

    def state(self, publication_id: int) -> dict[str, Any]:
        found = self.store.publication(publication_id)
        assert found is not None
        return found

    # Connecting

    def test_a_sign_in_is_used_once_and_keeps_the_token_encrypted(self) -> None:
        url = self.service.connect("clipfarm", REDIRECT)["url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        channel = self.service.complete("code", state)["channels"][0]
        self.assertEqual(channel["title"], "Night Clips")
        self.assertGreaterEqual(len(self.youtube.verifier), 43)
        self.assertEqual(
            self.secrets.get_value(f"publishing.channel_{channel['id']}_refresh"), "refresh-1"
        )
        with self.assertRaisesRegex(ValueError, "already used"):
            self.service.complete("code", state)
        with self.db.connection() as connection:
            stored = connection.execute("SELECT state_digest FROM publishing_attempts").fetchone()
        assert stored is not None
        self.assertNotEqual(stored["state_digest"], state)

    def test_only_a_loopback_callback_is_accepted(self) -> None:
        for redirect in (
            "https://127.0.0.1/oauth/youtube/callback",
            "http://evil.example/oauth/youtube/callback",
            "http://127.0.0.1/other",
        ):
            with self.assertRaisesRegex(ValueError, "this computer"):
                self.service.connect("clipfarm", redirect)

    def test_a_testing_apps_sign_in_expiry_is_kept_for_a_reminder(self) -> None:
        expires = datetime.now(UTC) + timedelta(days=7)
        self.youtube.channel = ConnectedChannel(
            "UC1", "Night Clips", "https://yt3.example/a", "r", expires
        )
        channel_id = self.connect()
        channel = self.store.channel(channel_id)
        assert channel is not None
        self.assertEqual(channel["sign_in_expires_at"], expires)

    def test_disconnect_forgets_the_channel_and_hands_unfinished_uploads_to_the_owner(self) -> None:
        self.youtube.channel = ConnectedChannel(
            "UC1", "Night Clips", "https://yt3.example/a", "refresh-1"
        )
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.make_clip("run-4")
        with self.db.connection() as connection:
            revision = connection.execute(
                "SELECT approved_revision_id FROM runs WHERE id='run-4'"
            ).fetchone()
        assert revision is not None
        sending = self.queue(
            channel_id,
            run_id="run-4",
            revision_id=revision["approved_revision_id"],
            idempotency_key="request-4",
        )
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET state='uploading',upload_started_at=now() WHERE id=%s",
                (sending["id"],),
            )
        disconnected = self.service.disconnect(channel_id)
        self.assertEqual(disconnected["state"], "disconnected")
        # YouTube's data about the channel is gone at once.
        self.assertEqual(disconnected["title"], "Disconnected channel")
        self.assertIsNone(disconnected["avatar_url"])
        self.assertEqual(disconnected["channel_id"], f"removed-{channel_id}")
        self.assertEqual(self.state(sending["id"])["state"], "unconfirmed")
        # Connecting the same channel again makes a fresh record.
        self.assertNotEqual(self.connect(), channel_id)
        self.assertEqual(self.youtube.revoked, ["refresh-1"])
        self.assertIsNone(self.secrets.get_value(f"publishing.channel_{channel_id}_refresh"))
        self.assertEqual(self.state(publication["id"])["state"], "cancelled")

    # Queueing

    def test_only_the_approved_revision_is_queued_as_the_owner_wrote_it(self) -> None:
        channel_id = self.connect()
        with self.assertRaisesRegex(ValueError, "approved version"):
            self.queue(channel_id, revision_id=self.revision + 1)
        self.make_clip("run-2", approved=False)
        with self.assertRaisesRegex(ValueError, "Approve this clip"):
            self.queue(channel_id, run_id="run-2")
        publication = self.queue(channel_id)
        # Nothing is added after the owner submits, as YouTube's policies require.
        self.assertEqual(publication["metadata"]["description"], "GTA RP")
        self.assertEqual(self.queue(channel_id)["id"], publication["id"])
        with self.assertRaisesRegex(ValueError, "already published or queued"):
            self.queue(channel_id, idempotency_key="request-2")

    def test_the_draft_uses_the_editors_caption_hashtags_and_tags_with_the_credit(self) -> None:
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO streamer_profiles(id,name,name_key) VALUES('p1','Behzinga','behzinga')"
            )
            connection.execute("UPDATE runs SET profile_id='p1' WHERE id='run-1'")
            connection.execute(
                "UPDATE clip_revisions SET decision=decision || %s WHERE id=%s",
                (
                    Jsonb(
                        {
                            "caption": "Kai mistimes the heist getaway <again>.",
                            "tags": ["GTA RP", "#heist", "gta rp", "Behzinga", "x" * 120],
                            "hashtags": ["#GTARP", "#Shorts", "heist fail", "clips", "extra"],
                        }
                    ),
                    self.revision,
                ),
            )
        channel_id = self.connect()
        self.service.update_channel(channel_id, ChannelDefaults(tags=("gaming",)), None)
        metadata = self.service.draft("run-1")["drafts"][0]["metadata"]
        self.assertEqual(
            metadata["description"],
            "Kai mistimes the heist getaway again.\n\n#Shorts #GTARP #heistfail #clips\n\n"
            "Clip from Behzinga's stream: https://twitch.tv/v/1",
        )
        # Owner defaults first, then the streamer, then the editor's, without repeats and within YouTube's limits.
        self.assertEqual(metadata["tags"][:4], ["gaming", "Behzinga", "GTA RP", "heist"])
        self.assertEqual(len(metadata["tags"][-1]), 100)
        VideoMetadata.model_validate(metadata)

    def test_a_clip_without_an_editor_caption_falls_back_to_its_title(self) -> None:
        channel_id = self.connect()
        description = self.service.draft("run-1")["drafts"][0]["metadata"]["description"]
        self.assertEqual(
            description,
            "The heist goes wrong\n\n#Shorts\n\nClip from Behzinga's stream: https://twitch.tv/v/1",
        )
        self.assertTrue(channel_id)

    def test_a_scheduled_upload_waits_for_its_time_and_can_go_now(self) -> None:
        channel_id = self.connect()
        later = datetime.now(UTC) + timedelta(hours=3)
        publication = self.queue(channel_id, publish_at=later)
        self.assertEqual(publication["scheduled_for"], later)
        self.assertFalse(self.runner().run_once("w"))
        with self.assertRaisesRegex(ValueError, "six months"):
            self.queue(
                channel_id, idempotency_key="request-2", publish_at=later + timedelta(days=400)
            )
        moved = self.service.reschedule(publication["id"], None)
        self.assertIsNone(moved["scheduled_for"])
        self.youtube.chunk_answers = [UploadProgress(-1, "video-1")]
        self.assertTrue(self.runner(chunk_bytes=16).run_once("w"))
        self.assertEqual(self.state(publication["id"])["state"], "processing")

    def test_auto_publish_queues_only_clips_approved_after_it_was_turned_on(self) -> None:
        channel_id = self.connect()
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO streamer_profiles(id,name,name_key) VALUES('p1','Behzinga','behzinga')"
            )
            connection.execute("UPDATE runs SET profile_id='p1' WHERE id='run-1'")
            # Approved before auto-publish existed: left alone.
            connection.execute(
                "INSERT INTO reviews(run_id,revision_id,action,created_at) "
                "VALUES('run-1',%s,'approve',now()-interval '1 day')",
                (self.revision,),
            )
        self.service.update_channel(channel_id, None, ["p1"], auto_publish=True)
        self.assertEqual(self.service.queue_automatic(), 0)
        later = self.make_clip("run-5")
        with self.db.connection() as connection:
            connection.execute("UPDATE runs SET profile_id='p1' WHERE id='run-5'")
            connection.execute(
                "INSERT INTO reviews(run_id,revision_id,action) VALUES('run-5',%s,'approve')",
                (later,),
            )
        self.assertEqual(self.service.queue_automatic(), 1)
        queued = self.service.publications("run-5")
        self.assertEqual([item["state"] for item in queued], ["queued"])
        self.assertIn("#Shorts", queued[0]["metadata"]["description"])
        # Once queued (or cancelled by the owner) it is never queued again.
        self.service.cancel(queued[0]["id"])
        self.assertEqual(self.service.queue_automatic(), 0)
        self.service.update_channel(channel_id, None, None, auto_publish=False)
        channel = self.store.channel(channel_id)
        assert channel is not None
        self.assertIsNone(channel["auto_publish_since"])

    def test_a_second_channel_needs_an_explicit_choice(self) -> None:
        first = self.connect()
        self.youtube.channel = ConnectedChannel("UC2", "Second", None, "refresh-2")
        second = self.connect()
        self.queue(first)
        with self.assertRaisesRegex(ValueError, "another channel"):
            self.queue(second, idempotency_key="request-2")
        self.queue(second, idempotency_key="request-2", allow_other_channel=True)
        self.assertEqual(self.service.draft("run-1")["channel_ids_used"], [first, second])

    def test_routing_proposes_the_streamers_channel(self) -> None:
        channel_id = self.connect()
        with self.db.connection() as connection:
            connection.execute(
                "INSERT INTO streamer_profiles(id,name,name_key) VALUES('p1','Behzinga','behzinga')"
            )
            connection.execute("UPDATE runs SET profile_id='p1' WHERE id='run-1'")
        self.service.update_channel(channel_id, None, ["p1"])
        draft = self.service.draft("run-1")
        self.assertEqual(draft["suggested_channel_id"], channel_id)
        self.assertEqual(draft["drafts"][0]["metadata"]["title"], "The heist goes wrong")

    # Uploading

    def test_an_upload_is_sent_in_chunks_then_published_with_its_real_privacy(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [
            UploadProgress(4),
            UploadProgress(8),
            UploadProgress(-1, "video-1"),
        ]
        runner = self.runner()
        self.assertTrue(runner.run_once("w"))
        self.assertEqual(self.youtube.chunks, [(0, 4), (4, 8), (8, 10)])
        processing = self.state(publication["id"])
        self.assertEqual((processing["state"], processing["video_id"]), ("processing", "video-1"))
        self.assertIsNone(
            self.secrets.get_value(f"publishing.publication_{publication['id']}_session")
        )
        self.make_due(publication["id"])
        self.assertTrue(runner.run_once("w"))
        published = self.state(publication["id"])
        self.assertEqual(published["state"], "published")
        # Requested public, kept private by an unaudited project.
        self.assertTrue(published["private_locked"])
        self.assertFalse(runner.run_once("w"))

    def test_a_crash_resumes_the_same_session_instead_of_a_second_video(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [UploadProgress(4), Crash()]
        with self.assertRaises(Crash):
            self.runner().run_once("w")
        self.make_due(publication["id"])
        self.youtube.resume_answers = [UploadProgress(4)]
        self.youtube.chunk_answers = [UploadProgress(8), UploadProgress(-1, "video-1")]
        self.runner().run_once("w")
        self.assertEqual(len(self.youtube.started), 1)
        self.assertEqual(self.state(publication["id"])["state"], "processing")

    def test_a_lost_session_before_the_last_bytes_starts_over_safely(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [UploadProgress(4), Crash()]
        with self.assertRaises(Crash):
            self.runner().run_once("w")
        self.make_due(publication["id"])
        self.youtube.resume_answers = [SessionExpired("gone")]
        self.runner().run_once("w")
        self.assertEqual(self.state(publication["id"])["state"], "uploading")
        self.youtube.chunk_answers = [UploadProgress(-1, "video-1")]
        self.runner(chunk_bytes=16).run_once("w")
        self.assertEqual(len(self.youtube.started), 2)
        self.assertEqual(self.state(publication["id"])["state"], "processing")

    def test_a_lost_session_after_the_last_bytes_asks_the_owner(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [Crash()]
        with self.assertRaises(Crash):
            self.runner(chunk_bytes=16).run_once("w")
        self.make_due(publication["id"])
        self.youtube.resume_answers = [SessionExpired("gone")]
        self.runner().run_once("w")
        self.assertEqual(self.state(publication["id"])["state"], "unconfirmed")
        self.assertEqual(len(self.youtube.started), 1)
        self.assertEqual(
            [row["id"] for row in self.service.overview()["unconfirmed"]], [publication["id"]]
        )
        confirmed = self.service.confirm(publication["id"], True, "abcdefghijk")
        self.assertEqual((confirmed["state"], confirmed["video_id"]), ("published", "abcdefghijk"))

    def test_failing_after_the_last_bytes_asks_the_owner_instead_of_failing(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [Unavailable("down")]
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET attempts=9 WHERE id=%s", (publication["id"],)
            )
        self.runner(chunk_bytes=16).run_once("w")
        found = self.state(publication["id"])
        self.assertEqual(found["state"], "unconfirmed")
        with self.assertRaisesRegex(ValueError, "already be on YouTube"):
            self.service.retry(publication["id"])
        self.assertIsNotNone(
            self.secrets.get_value(f"publishing.publication_{publication['id']}_session")
        )

    def test_a_finished_session_is_used_even_when_the_file_is_gone(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [Crash()]
        with self.assertRaises(Crash):
            self.runner(chunk_bytes=16).run_once("w")
        self.make_due(publication["id"])
        self.clip.unlink()
        self.youtube.resume_answers = [UploadProgress(-1, "video-1")]
        self.runner().run_once("w")
        self.assertEqual(self.state(publication["id"])["state"], "processing")

    def test_a_video_youtube_never_lists_is_not_called_published(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.chunk_answers = [UploadProgress(-1, "video-1")]
        self.runner(chunk_bytes=16).run_once("w")
        self.youtube.video = VideoStatus(processed=False, privacy="", found=False)
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET available_at=now(),processing_since=now()-interval '3 hours' "
                "WHERE id=%s",
                (publication["id"],),
            )
        self.runner().run_once("w")
        self.assertEqual(self.state(publication["id"])["state"], "unconfirmed")

    def test_a_channels_own_upload_limit_pauses_only_that_channel_for_hours(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.start_error = ChannelLimitReached("limit")
        self.runner().run_once("w")
        channel = self.store.channel(channel_id)
        assert channel is not None
        self.assertEqual(channel["pause_reason"], "channel_upload_limit")
        waited = channel["paused_until"] - datetime.now(UTC)
        self.assertAlmostEqual(waited.total_seconds(), 6 * 3600, delta=120)
        found = self.state(publication["id"])
        self.assertEqual((found["state"], found["upload_started_at"]), ("queued", None))

    def test_a_spent_quota_pauses_every_channel_of_the_project(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.start_error = QuotaExceeded("limit")
        self.runner().run_once("w")
        channel = self.store.channel(channel_id)
        assert channel is not None
        self.assertEqual(channel["paused_until"], quota_day(datetime.now(UTC))[1])
        found = self.state(publication["id"])
        self.assertEqual(found["state"], "queued")
        self.assertIsNone(found["upload_started_at"])
        self.make_due(publication["id"])
        self.assertFalse(self.runner().run_once("w"))

    def test_every_upload_is_listed_in_one_place_with_counts(self) -> None:
        channel_id = self.connect()
        first = self.queue(channel_id)
        with self.db.connection() as connection:
            connection.execute("UPDATE publications SET state='failed' WHERE id=%s", (first["id"],))
        listed = self.service.all_publications()
        self.assertEqual([row["id"] for row in listed], [first["id"]])
        self.assertEqual(listed[0]["clip_title"], "The heist goes wrong")
        self.assertEqual(listed[0]["channel_provider"], "youtube")
        self.assertEqual(self.service.all_publications(states=["published"]), [])
        self.assertEqual(self.service.publication_counts(), {"failed": 1})

    def test_a_channels_24_hour_cap_holds_back_its_new_uploads(self) -> None:
        channel_id = self.connect()
        first = self.queue(channel_id)
        # A day ago is outside the rolling window; within it the second upload waits.
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET upload_started_at=now()-interval '25 hours',state='published' "
                "WHERE id=%s",
                (first["id"],),
            )
        self.make_clip("run-3")
        with self.db.connection() as connection:
            revision = connection.execute(
                "SELECT approved_revision_id FROM runs WHERE id='run-3'"
            ).fetchone()
        assert revision is not None
        second = self.queue(
            channel_id,
            run_id="run-3",
            revision_id=revision["approved_revision_id"],
            idempotency_key="request-2",
        )
        capped = PublicationRunner(
            self.store,
            self.secrets,
            {"youtube": self.youtube},
            lambda provider, mode: CLIENT,
            lambda a: self.clip,
            100,
            channel_cap=1,
        )
        self.assertIsNotNone(
            self.store.claim(
                "w", 60, quota_day(datetime.now(UTC))[0], {"youtube": 100}, {"youtube": 1}
            )
        )
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET lease_token=NULL,lease_until=NULL WHERE id=%s",
                (second["id"],),
            )
            connection.execute(
                "UPDATE publications SET upload_started_at=now()-interval '1 hour' WHERE id=%s",
                (first["id"],),
            )
        self.assertFalse(capped.run_once("w"))
        channels = {row["id"]: row for row in self.store.channels(quota_day(datetime.now(UTC))[0])}
        self.assertEqual(channels[channel_id]["uploads_last_24h"], 1)

    def test_the_daily_cap_holds_back_new_uploads(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        runner = PublicationRunner(
            self.store,
            self.secrets,
            {"youtube": self.youtube},
            lambda provider, mode: CLIENT,
            lambda a: self.clip,
            0 + 1,
        )
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET upload_started_at=now(),state='published' WHERE id=%s",
                (publication["id"],),
            )
        self.make_clip("run-3")
        with self.db.connection() as connection:
            revision = connection.execute(
                "SELECT approved_revision_id FROM runs WHERE id='run-3'"
            ).fetchone()
        assert revision is not None
        self.queue(
            channel_id,
            run_id="run-3",
            revision_id=revision["approved_revision_id"],
            idempotency_key="request-3",
        )
        self.assertFalse(runner.run_once("w"))

    def test_a_refused_sign_in_marks_the_channel_for_reconnecting(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.token_error = ReconnectRequired("gone")
        self.runner().run_once("w")
        channel = self.store.channel(channel_id)
        assert channel is not None
        self.assertEqual(channel["state"], "reconnect_required")
        self.assertEqual(self.state(publication["id"])["state"], "queued")

    def test_a_failed_upload_can_be_retried_and_a_queued_one_cancelled(self) -> None:
        channel_id = self.connect()
        publication = self.queue(channel_id)
        self.youtube.video = VideoStatus(processed=False, privacy="", failure="duplicate")
        self.youtube.chunk_answers = [UploadProgress(-1, "video-1")]
        self.runner(chunk_bytes=16).run_once("w")
        self.make_due(publication["id"])
        self.runner().run_once("w")
        failed = self.state(publication["id"])
        self.assertEqual(failed["state"], "failed")
        self.assertIn("duplicate", failed["error_message"])
        retried = self.service.retry(publication["id"])
        self.assertEqual(retried["state"], "queued")
        # A re-upload counts against the daily cap again.
        self.assertIsNone(retried["upload_started_at"])
        self.assertEqual(self.service.cancel(publication["id"])["state"], "cancelled")


if __name__ == "__main__":
    unittest.main()

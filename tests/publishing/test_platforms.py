from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from psycopg.types.json import Jsonb
from support.postgres import requires_postgres

from clip_factory.features.publishing import OutcomeUnknown, PublicationRunner, PublishingService
from clip_factory.features.publishing.contracts import (
    AccessToken,
    ConnectedChannel,
    UploadProgress,
    VideoStatus,
)
from publishing import test_publishing as base

META_REDIRECT = "http://127.0.0.1:5173/oauth/meta/callback"


class FakeMeta(base.FakePublisher):
    """A Meta sign-in that brings one Page and its Instagram account."""

    label = "Meta"

    def complete(
        self, client: Any, redirect_uri: str, code: str, verifier: str
    ) -> list[ConnectedChannel]:
        return [
            ConnectedChannel("page-1", "Night Clips", None, "page-token", provider="facebook"),
            ConnectedChannel("ig-1", "@nightclips", None, "ig-token", provider="instagram"),
        ]


class FakePlatform(base.FakePublisher):
    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label
        self.rotated: str | None = None

    def access_token(self, client: Any, refresh_token: str) -> AccessToken:
        return AccessToken("access", datetime.now(UTC) + timedelta(hours=1), self.rotated)


@requires_postgres
class PlatformTests(base.PublishingTests):
    """TikTok, Facebook and Instagram share the queue; these cover what differs from YouTube."""

    def setUp(self) -> None:
        super().setUp()
        self.facebook = FakePlatform("Facebook")
        self.instagram = FakePlatform("Instagram")
        self.meta = FakeMeta()
        publishers = {
            "youtube": self.youtube,
            "facebook": self.facebook,
            "instagram": self.instagram,
        }
        self.service = PublishingService(
            self.store,
            self.secrets,
            publishers,
            {"youtube": self.youtube, "meta": self.meta},
            lambda provider, mode: base.CLIENT,
            lambda: 100,
        )
        self.publishers = publishers

    def connect_meta(self) -> dict[str, int]:
        url = self.service.connect("own", META_REDIRECT, "meta")["url"]
        state = parse_qs(urlsplit(url).query)["state"][0]
        rows = self.service.complete("code", state)["channels"]
        return {row["provider"]: int(row["id"]) for row in rows}

    def platform_runner(self) -> PublicationRunner:
        return PublicationRunner(
            self.store,
            self.secrets,
            self.publishers,
            lambda provider, mode: base.CLIENT,
            lambda artifact: self.clip,
            100,
            chunk_bytes=16,
        )

    def test_one_meta_sign_in_connects_a_page_and_its_instagram_account(self) -> None:
        channels = self.connect_meta()
        self.assertEqual(set(channels), {"facebook", "instagram"})
        rows = {row["provider"]: row for row in self.store.channels(datetime.now(UTC))}
        # Each Meta account counts its own posts, not a shared project's.
        self.assertNotEqual(rows["facebook"]["client_key"], rows["instagram"]["client_key"])
        self.assertEqual(
            self.secrets.get_value(f"publishing.channel_{channels['facebook']}_refresh"),
            "page-token",
        )

    def test_a_meta_draft_is_public_without_shorts_or_tags(self) -> None:
        channels = self.connect_meta()
        drafts = {item["provider"]: item for item in self.service.draft("run-1")["drafts"]}
        facebook = drafts["facebook"]
        self.assertEqual(facebook["visibility_options"], ["public"])
        self.assertEqual(facebook["metadata"]["visibility"], "public")
        self.assertEqual(facebook["metadata"]["tags"], [])
        self.assertNotIn("#Shorts", facebook["metadata"]["description"])
        self.assertIn("twitch.tv/v/1", facebook["metadata"]["description"])
        with self.assertRaisesRegex(ValueError, "visibility"):
            self.queue(channels["facebook"], metadata={"title": "Heist", "visibility": "private"})
        with self.assertRaisesRegex(ValueError, "2200"):
            self.queue(
                channels["instagram"],
                metadata={"title": "Heist", "description": "x" * 2201, "visibility": "public"},
            )
        queued = self.queue(
            channels["instagram"],
            metadata={
                "title": "Heist",
                "description": "Caption",
                "tags": ["gta"],
                "visibility": "public",
            },
        )
        self.assertEqual(queued["metadata"]["tags"], [])

    def test_one_clip_can_go_to_each_platform_without_the_second_channel_check(self) -> None:
        youtube = self.connect()
        channels = self.connect_meta()
        self.queue(youtube)
        queued = self.queue(
            channels["facebook"],
            metadata={"title": "Heist", "description": "C", "visibility": "public"},
        )
        self.assertEqual(queued["state"], "queued")

    def test_a_platforms_own_post_id_and_link_are_kept(self) -> None:
        channels = self.connect_meta()
        publication = self.queue(
            channels["instagram"],
            metadata={"title": "Heist", "description": "Caption", "visibility": "public"},
        )
        self.instagram.chunk_answers = [self.progress(10, "container-1")]
        self.instagram.video = VideoStatus(
            processed=True,
            privacy="public",
            video_id="media-1",
            url="https://www.instagram.com/reel/abc/",
            published=True,
        )
        runner = self.platform_runner()
        runner.run_once("w")
        self.make_due(publication["id"])
        runner.run_once("w")
        found = self.store.publication(publication["id"])
        assert found is not None
        self.assertEqual(
            (found["state"], found["video_id"], found["public_url"]),
            ("published", "media-1", "https://www.instagram.com/reel/abc/"),
        )

    def test_a_post_never_published_is_handed_to_the_owner(self) -> None:
        channels = self.connect_meta()
        publication = self.queue(
            channels["instagram"],
            metadata={"title": "Heist", "description": "Caption", "visibility": "public"},
        )
        self.instagram.chunk_answers = [self.progress(10, "container-1")]
        self.instagram.video = VideoStatus(processed=False, privacy="", published=False)
        runner = self.platform_runner()
        runner.run_once("w")
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET available_at=now(),processing_since=now()-interval '3 hours' WHERE id=%s",
                (publication["id"],),
            )
        runner.run_once("w")
        found = self.store.publication(publication["id"])
        assert found is not None
        self.assertEqual((found["state"], found["error_code"]), ("unconfirmed", "not_published"))
        # The owner found it on Instagram and pastes its link.
        confirmed = self.service.confirm(
            publication["id"], True, "https://www.instagram.com/reel/abc/"
        )
        self.assertEqual(confirmed["public_url"], "https://www.instagram.com/reel/abc/")

    def test_a_rotated_refresh_token_replaces_the_stored_one(self) -> None:
        channels = self.connect_meta()
        self.queue(
            channels["facebook"],
            metadata={"title": "Heist", "description": "C", "visibility": "public"},
        )
        self.facebook.rotated = "page-token-2"
        self.facebook.chunk_answers = [self.progress(10, "video-1")]
        self.platform_runner().run_once("w")
        self.assertEqual(
            self.secrets.get_value(f"publishing.channel_{channels['facebook']}_refresh"),
            "page-token-2",
        )

    def test_a_pasted_link_must_be_on_the_channels_platform(self) -> None:
        channels = self.connect_meta()
        publication = self.queue(
            channels["facebook"],
            metadata={"title": "Heist", "description": "C", "visibility": "public"},
        )
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE publications SET state='unconfirmed' WHERE id=%s", (publication["id"],)
            )
        with self.assertRaisesRegex(ValueError, "Facebook"):
            self.service.confirm(
                publication["id"], True, "https://www.youtube.com/shorts/abcdefghijk"
            )

    def test_an_unknown_publishing_outcome_goes_to_the_owner(self) -> None:
        channels = self.connect_meta()
        publication = self.queue(
            channels["instagram"],
            metadata={"title": "Heist", "description": "Caption", "visibility": "public"},
        )
        self.instagram.chunk_answers = [self.progress(10, "container-1")]
        runner = self.platform_runner()
        runner.run_once("w")
        self.make_due(publication["id"])

        def lost(token: str, video_id: str) -> VideoStatus:
            raise OutcomeUnknown("Instagram did not confirm the post (unavailable)")

        self.instagram.status = lost  # type: ignore[method-assign]
        runner.run_once("w")
        found = self.store.publication(publication["id"])
        assert found is not None
        self.assertEqual(found["state"], "unconfirmed")

    def test_a_long_caption_keeps_its_credit_line(self) -> None:
        self.connect_meta()
        with self.db.connection() as connection:
            connection.execute(
                "UPDATE clip_revisions SET decision=decision || %s",
                (Jsonb({"caption": "x" * 3000}),),
            )
        drafts = {item["provider"]: item for item in self.service.draft("run-1")["drafts"]}
        caption = drafts["instagram"]["metadata"]["description"]
        self.assertLessEqual(len(caption), 2200)
        self.assertTrue(caption.endswith("https://twitch.tv/v/1"))

    def test_a_redirect_with_a_password_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.service.connect("own", "http://:secret@127.0.0.1:5173/oauth/meta/callback", "meta")

    @staticmethod
    def progress(received: int, video_id: str) -> UploadProgress:
        return UploadProgress(received, video_id)


# The inherited YouTube tests already run from test_publishing; only the tests above run here.
for _name in [name for name in dir(base.PublishingTests) if name.startswith("test_")]:
    if _name not in PlatformTests.__dict__:
        setattr(PlatformTests, _name, None)

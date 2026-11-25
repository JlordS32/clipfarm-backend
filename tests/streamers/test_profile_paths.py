import base64
import unittest

from clip_factory.features.processing import NormalizedRectangle
from clip_factory.features.providers.contracts import ChannelIdentity
from clip_factory.features.scans.store import ScanStore
from clip_factory.features.streamers.profiles import (
    ChannelAlreadyLinked,
    StreamerProfiles,
    _validated_avatar,
    bind_run_profile,
    ensure_profile,
)
from tests.support.postgres import IsolatedSchema, requires_postgres

CHANNEL = "UC" + "a" * 22
URL = "https://www.youtube.com/watch?v=iatsOnNoLiI"


class AvatarTests(unittest.TestCase):
    def test_only_small_real_webp_images_are_accepted(self) -> None:
        webp = (
            "data:image/webp;base64," + base64.b64encode(b"RIFF\x00\x00\x00\x00WEBPVP8 ").decode()
        )
        self.assertEqual(_validated_avatar(webp), webp)
        self.assertIsNone(_validated_avatar(None))
        png = "data:image/webp;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nxxxxxxxx").decode()
        for bad in (
            "data:image/png;base64,AAAA",
            "data:image/webp;base64,@@@",
            png,
            "data:image/webp;base64," + "A" * 40_000,
        ):
            with self.subTest(bad=bad[:40]), self.assertRaises(ValueError):
                _validated_avatar(bad)


@requires_postgres
class ProfilePathTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("profiles")
        self.addCleanup(schema.close)
        self.db = schema.db
        self.profiles = StreamerProfiles(self.db)

    def bind(self, creator: str, channel: dict | None = None) -> tuple[dict, str | None]:
        metadata: dict = {"credit": {"creator": creator}, "profile_id": "stale"}
        if channel:
            metadata["source_channel"] = channel
        with self.db.connection() as connection:
            return bind_run_profile(connection, metadata)

    def test_runs_bind_to_one_profile_per_channel_and_name(self) -> None:
        youtube = {"provider": "youtube", "channel_id": CHANNEL, "handle": "@streamer"}
        _, first = self.bind("Streamer", youtube)
        _, renamed = self.bind("Streamer Clips", youtube)
        self.assertEqual(first, renamed)
        _, by_name = self.bind("  kai   cenat ")
        _, again = self.bind("Kai Cenat")
        self.assertEqual(by_name, again)
        metadata, none = self.bind("   ")
        self.assertIsNone(none)
        self.assertNotIn("profile_id", metadata)

    def test_a_channel_owned_elsewhere_cannot_be_linked_and_missing_links_are_reported(
        self,
    ) -> None:
        with self.db.connection() as connection:
            first = ensure_profile(connection, name="First")
            second = ensure_profile(connection, name="Second")
        assert first is not None and second is not None
        identity = ChannelIdentity("twitch", "streamer")
        self.profiles.link_channel(first, identity)
        with self.assertRaises(ChannelAlreadyLinked):
            self.profiles.link_channel(second, identity)
        with self.assertRaises(LookupError):
            self.profiles.link_channel(
                second, ChannelIdentity("twitch", "other"), replace_id="missing"
            )
        with self.assertRaises(LookupError):
            self.profiles.unlink_channel(second, "missing")

    def test_merging_moves_channels_and_removes_the_source(self) -> None:
        with self.db.connection() as connection:
            source = ensure_profile(
                connection, name="Source", identity=ChannelIdentity("twitch", "source")
            )
            target = ensure_profile(connection, name="Target")
        assert source is not None and target is not None
        with self.assertRaises(ValueError):
            self.profiles.merge(target, target)
        with self.assertRaises(LookupError):
            self.profiles.merge("missing", target)
        merged = self.profiles.merge(source, target)
        self.assertEqual(merged["id"], target)
        with self.db.connection() as connection:
            owner = connection.execute(
                "SELECT profile_id FROM streamer_channels WHERE channel_id='source'"
            ).fetchone()
            gone = connection.execute(
                "SELECT 1 FROM streamer_profiles WHERE id=%s", (source,)
            ).fetchone()
        self.assertEqual((owner["profile_id"], gone), (target, None))


@requires_postgres
class OwnerWebcamBoxTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = IsolatedSchema("webcam_box")
        self.addCleanup(schema.close)
        self.store = ScanStore(schema.db)
        with schema.db.connection() as connection:
            connection.execute(
                "INSERT INTO recording_scans(id,idempotency_key,url,model,state,detector,max_candidates) "
                "VALUES('rec','rec',%s,'m','ready','{}',10)",
                (URL,),
            )

    def test_the_owner_sets_replaces_and_clears_a_recordings_box(self) -> None:
        box = NormalizedRectangle(x=0.0, y=0.4, width=0.25, height=0.25)
        scan = self.store.set_webcam_box("rec", box)
        self.assertEqual((scan["webcam_box_origin"], scan["webcam_box"]["width"]), ("owner", 0.25))
        cleared = self.store.set_webcam_box("rec", None)
        self.assertEqual((cleared["webcam_box"], cleared["webcam_box_origin"]), (None, None))
        with self.assertRaises(LookupError):
            self.store.set_webcam_box("missing", box)


if __name__ == "__main__":
    unittest.main()

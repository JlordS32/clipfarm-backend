import unittest

from clip_factory.features.providers.page_image import page_image, public_image


class PageImageTests(unittest.TestCase):
    def test_only_public_cdn_images_are_kept(self) -> None:
        kept = "https://static-cdn.jtvnw.net/cf_vods/abc/thumb/thumb0-320x180.jpg"
        self.assertEqual(public_image(kept), kept)
        self.assertIsNone(public_image("https://evil.test/thumb.jpg"))
        self.assertIsNone(public_image("http://static-cdn.jtvnw.net/a.jpg"))
        # Twitch puts its site logo on every VOD page; it is not the recording's still.
        self.assertIsNone(
            public_image("https://static-cdn.jtvnw.net/ttv-static-metadata/twitch_logo3.jpg")
        )

    def test_twitch_page_image_comes_from_the_preview_tag(self) -> None:
        image = "https://static-cdn.jtvnw.net/cf_vods/abc/thumb/thumb0-640x360.jpg"
        html = f'<meta property="og:image" content="{image}"/>'
        self.assertEqual(page_image("https://www.twitch.tv/videos/1", lambda _url: html), image)

    def test_a_page_that_cannot_be_read_has_no_image(self) -> None:
        def fail(_url: str) -> str:
            raise OSError("down")

        self.assertIsNone(page_image("https://www.twitch.tv/videos/1", fail))

import unittest
from unittest.mock import Mock, patch

from clip_factory.features.scans import service as scan_service
from clip_factory.features.scans.service import ScanService


class PosterRetryTests(unittest.TestCase):
    def service(self, thumbnail: str | None) -> tuple[ScanService, Mock]:
        store = Mock(poster=Mock(return_value=("https://www.twitch.tv/videos/1", thumbnail)))
        return (
            ScanService(
                store,
                Mock(),
                max_candidates=lambda: 20,
                detector_id="d",
                ranker_id="r",
                editorial_runtime=lambda: "x",
            ),
            store,
        )

    def test_a_known_poster_is_returned_without_fetching(self) -> None:
        service, _ = self.service("https://static-cdn.jtvnw.net/still.jpg")
        with patch.object(scan_service, "page_image") as fetch:
            self.assertEqual(service.poster("scan"), "https://static-cdn.jtvnw.net/still.jpg")
        fetch.assert_not_called()

    def test_a_miss_is_retried_later_not_on_every_view_and_not_never(self) -> None:
        service, store = self.service("")
        with (
            patch.object(
                scan_service, "page_image", side_effect=[None, "https://static-cdn.jtvnw.net/s.jpg"]
            ) as fetch,
            patch.object(scan_service, "monotonic", side_effect=[0.0, 0.0, 10.0, 700.0]),
            patch.object(scan_service, "resolve_recording", return_value=Mock(thumbnail=None)),
        ):
            for _ in range(2):
                with self.assertRaises(LookupError):
                    service.poster("scan")
            self.assertEqual(service.poster("scan"), "https://static-cdn.jtvnw.net/s.jpg")
        self.assertEqual(fetch.call_count, 2)
        store.remember_thumbnail.assert_called_once_with(
            "scan", "https://static-cdn.jtvnw.net/s.jpg", replacing=""
        )

    def test_a_stored_twitch_logo_is_replaced_by_the_vods_own_still(self) -> None:
        logo = "https://static-cdn.jtvnw.net/ttv-static-metadata/twitch_logo3.jpg"
        still = "https://static-cdn.jtvnw.net/cf_vods/abc//thumb/thumb0-0x0.jpg"
        service, store = self.service(logo)
        with (
            patch.object(scan_service, "page_image", return_value=None),
            patch.object(scan_service, "resolve_recording", return_value=Mock(thumbnail=still)),
        ):
            self.assertEqual(service.poster("scan"), still)
        store.remember_thumbnail.assert_called_once_with("scan", still, replacing=logo)

    def test_unreadable_metadata_is_a_miss_not_a_failure(self) -> None:
        service, _ = self.service(None)
        with (
            patch.object(scan_service, "page_image", return_value=None),
            patch.object(scan_service, "resolve_recording", side_effect=RuntimeError("down")),
            self.assertRaises(LookupError),
        ):
            service.poster("scan")


if __name__ == "__main__":
    unittest.main()

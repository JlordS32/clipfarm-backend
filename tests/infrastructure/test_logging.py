import logging
import unittest

import httpx2

from clip_factory.infrastructure.logging import configure_logging


class RequestLoggingTests(unittest.TestCase):
    def test_http_request_lines_with_tokens_in_the_url_are_not_logged(self) -> None:
        configure_logging()
        self.addCleanup(logging.getLogger("httpx2").setLevel, logging.NOTSET)
        client = httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(200)))
        with self.assertNoLogs("httpx2", level=logging.INFO):
            client.get("https://graph.facebook.com/v27.0/1?access_token=SECRET")

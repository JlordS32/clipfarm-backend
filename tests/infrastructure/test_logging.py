import logging
import unittest

from clip_factory.infrastructure.logging import configure_logging


class RequestLoggingTests(unittest.TestCase):
    def test_http_clients_do_not_log_request_urls(self) -> None:
        # Their INFO line is the full request URL, which can carry a token or a signed upload address.
        configure_logging()
        for name in ("httpx", "httpx2", "httpcore"):
            self.addCleanup(logging.getLogger(name).setLevel, logging.NOTSET)
            self.assertFalse(logging.getLogger(name).isEnabledFor(logging.INFO))

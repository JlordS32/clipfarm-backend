import logging
from typing import Any

import httpx2 as httpx

from clip_factory.infrastructure.logging import log_event

from .contracts import Unavailable

REQUEST_TIMEOUT_SECONDS = 30.0
CHUNK_TIMEOUT_SECONDS = 300.0
logger = logging.getLogger(__name__)


class TokenRejected(Unavailable):
    """An access token stopped working early. A fresh one is fetched before trying again."""

    code = "token_rejected"


class PlatformHttp:
    """One HTTP client per platform, whose network failures all mean "try again later"."""

    label = "the platform"

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self.http = httpx.Client(transport=transport, timeout=REQUEST_TIMEOUT_SECONDS)

    def _send(self, method: str, url: str, action: str, **options: Any) -> httpx.Response:
        try:
            return self.http.request(method, url, **options)
        except httpx.TransportError as error:
            log_event(
                logger,
                logging.WARNING,
                "publishing.platform.unreachable",
                platform=self.label,
                action=action,
                reason=type(error).__name__,
            )
            raise Unavailable(f"Could not reach {self.label}") from None


def json_body(response: httpx.Response) -> dict[str, Any]:
    """The answer as a JSON object, or empty when it is anything else."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}

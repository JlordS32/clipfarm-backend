import secrets
import tempfile

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MINIMUM_TOKEN_LENGTH = 32
MULTIPART_OVERHEAD_BYTES = 1024 * 1024
BODY_BUFFER_BYTES = 1024 * 1024
# Unauthenticated routes (health checks, unknown paths) take no real body, so a caller without the token
# cannot make the service buffer an upload-sized request.
PUBLIC_BODY_LIMIT_BYTES = 64 * 1024


class OwnerBoundary:
    def __init__(
        self, app: ASGIApp, token: str, upload_limit_bytes: int, previous_token: str | None = None
    ) -> None:
        # The previous token keeps clients working while they move to a rotated token.
        tokens = [token] if previous_token is None else [token, previous_token]
        if any(len(value) < MINIMUM_TOKEN_LENGTH for value in tokens):
            raise ValueError("API token must contain at least 32 characters")
        if len(set(tokens)) != len(tokens):
            raise ValueError("The previous API token must differ from the current one")
        self.app = app
        self.expected = [("Bearer " + value).encode("utf-8") for value in tokens]
        self.body_limit = upload_limit_bytes + MULTIPART_OVERHEAD_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        body_limit = PUBLIC_BODY_LIMIT_BYTES
        if path == "/v1" or path.startswith("/v1/"):
            values = [value for key, value in scope["headers"] if key == b"authorization"]
            # Every token is compared, so timing does not reveal which one a header resembles.
            matches = [
                secrets.compare_digest(values[0], expected)
                for expected in self.expected
                if len(values) == 1
            ]
            if not any(matches):
                await JSONResponse(
                    {"detail": "Unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
                return
            body_limit = self.body_limit
        # Bound actual bytes before multipart parsing, including chunked requests.
        with tempfile.SpooledTemporaryFile(max_size=BODY_BUFFER_BYTES) as body:
            received = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                received += len(chunk)
                if received > body_limit:
                    await JSONResponse({"detail": "Request too large"}, status_code=413)(
                        scope, receive, send
                    )
                    return
                body.write(chunk)
                if not message.get("more_body", False):
                    break
            body.seek(0)
            exhausted = False

            async def replay() -> Message:
                nonlocal exhausted
                if exhausted:
                    return await receive()
                chunk = body.read(BODY_BUFFER_BYTES)
                exhausted = body.tell() == received
                return {"type": "http.request", "body": chunk, "more_body": not exhausted}

            await self.app(scope, replay, send)

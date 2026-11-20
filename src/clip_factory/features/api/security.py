import secrets
import tempfile

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MINIMUM_TOKEN_LENGTH = 32
MULTIPART_OVERHEAD_BYTES = 1024 * 1024
BODY_BUFFER_BYTES = 1024 * 1024


class OwnerBoundary:
    def __init__(self, app: ASGIApp, token: str, upload_limit_bytes: int) -> None:
        if len(token) < MINIMUM_TOKEN_LENGTH:
            raise ValueError("API token must contain at least 32 characters")
        self.app = app
        self.expected = ("Bearer " + token).encode("utf-8")
        self.body_limit = upload_limit_bytes + MULTIPART_OVERHEAD_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"]
        if path == "/v1" or path.startswith("/v1/"):
            values = [value for key, value in scope["headers"] if key == b"authorization"]
            if len(values) != 1 or not secrets.compare_digest(values[0], self.expected):
                await JSONResponse(
                    {"detail": "Unauthorized"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
                return
        # Bound actual bytes before multipart parsing, including chunked requests.
        with tempfile.SpooledTemporaryFile(max_size=BODY_BUFFER_BYTES) as body:
            received = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                received += len(chunk)
                if received > self.body_limit:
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

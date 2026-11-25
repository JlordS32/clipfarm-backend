import asyncio
import json
import threading
from collections.abc import AsyncIterator
from time import monotonic
from typing import Annotated, Any

from fastapi import FastAPI, Header, HTTPException, Query
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from clip_factory.infrastructure.concurrency import ConcurrencyLimit, ConcurrencyLimitReached
from clip_factory.infrastructure.database import Database

from .feed import ChangeFeed

BIGINT_MAX = (1 << 63) - 1
POLL_SECONDS = 1.0
HEARTBEAT_SECONDS = 15.0
CONNECTION_LIFETIME_SECONDS = 60.0
RECONNECT_MILLISECONDS = 1000
# A few dashboard tabs need a stream each; more than this is runaway reconnects or abuse.
MAXIMUM_STREAMS = 8
# Set when the API begins shutting down; open streams end at their next poll so the browser reconnects later.
_shutting_down = threading.Event()


def stop_event_streams() -> None:
    _shutting_down.set()


def _frame(event: str, cursor: int, data: dict[str, Any]) -> str:
    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    return f"id: {cursor}\nevent: {event}\ndata: {payload}\n\n"


async def stream_frames(feed: ChangeFeed, cursor: int) -> AsyncIterator[str]:
    yield f"retry: {RECONNECT_MILLISECONDS}\n" + _frame("ready", cursor, {"cursor": cursor})
    started = last_frame = monotonic()
    while monotonic() - started < CONNECTION_LIFETIME_SECONDS and not _shutting_down.is_set():
        changes = await run_in_threadpool(feed.after, cursor)
        if changes:
            for change in changes:
                yield _frame("change", change.cursor, change.payload)
                cursor = change.cursor
            last_frame = monotonic()
            continue
        if monotonic() - last_frame >= HEARTBEAT_SECONDS:
            yield ": heartbeat\n\n"
            last_frame = monotonic()
        await asyncio.sleep(POLL_SECONDS)


def register_event_stream_routes(app: FastAPI, database: Database) -> None:
    feed = ChangeFeed(database)
    # A slot outlives a connection by a margin, so one that never released still frees itself.
    streams = ConcurrencyLimit(
        MAXIMUM_STREAMS, lease_seconds=CONNECTION_LIFETIME_SECONDS + HEARTBEAT_SECONDS
    )

    async def held_stream(cursor: int, key: object) -> AsyncIterator[str]:
        try:
            async for frame in stream_frames(feed, cursor):
                yield frame
        finally:
            streams.release(key)

    @app.get("/v1/events/stream")
    async def event_stream(
        after: Annotated[int | None, Query(ge=0, le=BIGINT_MAX)] = None,
        last_event_id: Annotated[
            int | None, Header(alias="Last-Event-ID", ge=0, le=BIGINT_MAX)
        ] = None,
    ) -> StreamingResponse:
        cursor = last_event_id if last_event_id is not None else after
        if cursor is None:
            cursor = await run_in_threadpool(feed.tail)
        try:
            key = streams.acquire()
        except ConcurrencyLimitReached:
            raise HTTPException(
                status_code=429, detail="Too many event streams", headers={"Retry-After": "5"}
            ) from None
        return StreamingResponse(
            held_stream(cursor, key),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )

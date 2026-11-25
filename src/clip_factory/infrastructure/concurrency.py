import threading
from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic


class ConcurrencyLimitReached(RuntimeError):
    """Every slot is taken; the caller should try again shortly instead of waiting in line."""


class ConcurrencyLimit:
    """A non-blocking cap on work running at once in this process. With `lease_seconds`, a slot whose holder
    never released it (a stream dropped before it started) frees itself after that long."""

    def __init__(self, limit: int, lease_seconds: float | None = None) -> None:
        if limit < 1:
            raise ValueError("A concurrency limit needs at least one slot")
        self.limit = limit
        self.lease_seconds = lease_seconds
        self._held: dict[object, float] = {}
        self._lock = threading.Lock()

    def acquire(self) -> object:
        now = monotonic()
        with self._lock:
            if self.lease_seconds is not None:
                expired = [
                    key for key, started in self._held.items() if now - started > self.lease_seconds
                ]
                for key in expired:
                    del self._held[key]
            if len(self._held) >= self.limit:
                raise ConcurrencyLimitReached("Too many requests of this kind are running")
            key = object()
            self._held[key] = now
            return key

    def release(self, key: object) -> None:
        with self._lock:
            self._held.pop(key, None)

    @contextmanager
    def slot(self) -> Iterator[None]:
        key = self.acquire()
        try:
            yield
        finally:
            self.release(key)

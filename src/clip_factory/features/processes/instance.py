import os
import socket
import sys
from pathlib import Path
from typing import IO


class InstanceRunning(RuntimeError):
    """Another ClipFarm factory already runs for this data folder or holds the API port."""


class InstanceLock:
    """An exclusive lock on a file, held for the life of `clipfarm start`. The operating system releases it when
    the process ends, however it ends, so a crashed instance never leaves a stale lock behind."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._file: IO[bytes] | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.path.open("a+b")
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise InstanceRunning(
                f"ClipFarm is already running for this data folder (lock {self.path.name})"
            ) from None
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()).encode("ascii"))
        handle.flush()
        self._file = handle

    def release(self) -> None:
        if self._file is None:
            return
        if sys.platform == "win32":
            import msvcrt

            self._file.seek(0)
            msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
        self._file.close()
        self._file = None


def ensure_port_free(host: str, port: int) -> None:
    """Fails when something already listens on the API port. Uvicorn binds with SO_REUSEADDR, which on Windows
    lets a second server share a port that is in use, so the check binds exclusively first."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if sys.platform == "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            probe.bind((host, port))
        except OSError:
            raise InstanceRunning(
                f"Port {port} is already in use; is ClipFarm already running?"
            ) from None

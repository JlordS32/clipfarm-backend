import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from clip_factory.infrastructure.cpu import background_priority

POLL_SECONDS = 1.0
RESTART_INITIAL_SECONDS = 2.0
RESTART_MAXIMUM_SECONDS = 60.0
# A child that stayed up this long is healthy again, so its restart backoff resets.
STABLE_SECONDS = 60.0
STOP_TIMEOUT_SECONDS = 15.0
# Ctrl+C in the console reaches every child too. A child that exits this way is shutting down with the API, not
# crashing: 130 is a handled interrupt, -2 is SIGINT on POSIX and 3221225786 is STATUS_CONTROL_C_EXIT on Windows.
INTERRUPTED_EXIT_CODES = frozenset({130, -2, 3221225786})

Launcher = Callable[[list[str], dict[str, str] | None], subprocess.Popen[bytes]]


Containment = Callable[[int], None]


def _launch(command: list[str], environment: dict[str, str] | None) -> subprocess.Popen[bytes]:
    # Scanner, workers and publisher run below normal priority, and so does every encoder they start, so a long
    # render never starves the desktop.
    return subprocess.Popen(command, env=environment, **background_priority())


@dataclass(frozen=True)
class ChildSpec:
    name: str
    command: list[str]
    environment: dict[str, str] | None = None


@dataclass
class _Child:
    spec: ChildSpec
    process: subprocess.Popen[bytes] | None = None
    started: float = 0.0
    backoff: float = RESTART_INITIAL_SECONDS
    restart_at: float | None = None
    restarts: int = 0


class Supervisor:
    """Keeps background processes running next to the API and restarts them after a crash."""

    def __init__(
        self,
        specs: list[ChildSpec],
        *,
        launch: Launcher = _launch,
        clock: Callable[[], float] = time.monotonic,
        report: Callable[[str], None] = print,
        contain: Containment | None = None,
    ) -> None:
        self.children = [_Child(spec) for spec in specs]
        # Ties each child's life to this process (a Windows Job Object), so killing `clipfarm start` without
        # Ctrl+C does not leave scanners and workers running on old code.
        self.contain = contain
        self.launch = launch
        self.clock = clock
        self.report = report
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._watch, name="clipfarm-supervisor", daemon=True)

    def start(self) -> None:
        for child in self.children:
            self._spawn(child)
        self._thread.start()

    def poll(self) -> None:
        now = self.clock()
        for child in self.children:
            if child.process is not None and child.process.poll() is None:
                if now - child.started >= STABLE_SECONDS:
                    child.backoff = RESTART_INITIAL_SECONDS
                continue
            if child.process is not None:
                code = child.process.returncode
                child.process = None
                if code in INTERRUPTED_EXIT_CODES:
                    self.report(f"{child.spec.name} stopped by Ctrl+C")
                    continue
                child.restart_at = now + child.backoff
                self.report(
                    f"{child.spec.name} exited with code {code}; restarting in {child.backoff:.0f}s"
                )
                child.backoff = min(child.backoff * 2, RESTART_MAXIMUM_SECONDS)
            if (
                child.restart_at is not None
                and now >= child.restart_at
                and not self._stopping.is_set()
            ):
                child.restarts += 1
                self._spawn(child)

    def stop(self) -> None:
        self._stopping.set()
        if self._thread.is_alive():
            self._thread.join(timeout=POLL_SECONDS * 5)
        for child in self.children:
            process = child.process
            if process is None or process.poll() is not None:
                continue
            process.terminate()
            try:
                process.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=STOP_TIMEOUT_SECONDS)

    def _spawn(self, child: _Child) -> None:
        child.process = self.launch(child.spec.command, child.spec.environment)
        child.started = self.clock()
        child.restart_at = None
        if self.contain is not None:
            try:
                self.contain(child.process.pid)
            except OSError as error:
                self.report(f"{child.spec.name} could not be tied to this process: {error}")
        self.report(f"{child.spec.name} started (pid {child.process.pid})")

    def _watch(self) -> None:
        while not self._stopping.wait(POLL_SECONDS):
            self.poll()

import os
import sys
import time
from pathlib import Path

BOOTSTRAP_TIMEOUT_SECONDS = 30
BOOTSTRAP_POLL_SECONDS = 0.01
READY_FILENAME = "stage.ready"
PID_FILENAME = "stage.pid"


def main() -> None:
    ready = Path(sys.argv[1]).resolve().parent / READY_FILENAME
    pid_path = ready.parent / PID_FILENAME
    temporary = pid_path.with_suffix(".tmp")
    temporary.write_text(str(os.getpid()), encoding="utf-8")
    temporary.replace(pid_path)
    deadline = time.monotonic() + BOOTSTRAP_TIMEOUT_SECONDS
    while not ready.is_file():
        if time.monotonic() >= deadline:
            raise TimeoutError("Stage containment admission was not received")
        time.sleep(BOOTSTRAP_POLL_SECONDS)

    # Application adapters may spawn descendants only after containment is assigned.
    from clip_factory.app.worker.entry import main as execute

    execute()


if __name__ == "__main__":
    main()

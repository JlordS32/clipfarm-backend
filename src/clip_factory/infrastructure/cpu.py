"""How hard background media work may push this computer's CPU.

Encoding and transcription would otherwise take every core for minutes at a time, and with several media jobs and a
scan running at once that keeps a laptop at full load and full heat. Each encoder and transcriber gets a share of the
threads instead, and the factory's processes run below normal priority so the desktop stays responsive.
"""

import os
import subprocess
import sys
from typing import Any

MEDIA_THREADS_ENV = "CLIPFARM_MEDIA_THREADS"
MAXIMUM_MEDIA_THREADS = 64
# Half the logical processors leaves room for the system, the browser and other media jobs.
MINIMUM_DEFAULT_THREADS = 2
# Unix niceness for background work: lower priority than interactive programs, still well ahead of idle work.
BACKGROUND_NICENESS = 5


def media_threads() -> int:
    """Threads one encoder or transcriber may use: CLIPFARM_MEDIA_THREADS, or half the logical processors."""
    configured = os.getenv(MEDIA_THREADS_ENV, "").strip()
    if not configured:
        return max(MINIMUM_DEFAULT_THREADS, (os.cpu_count() or MINIMUM_DEFAULT_THREADS * 2) // 2)
    try:
        threads = int(configured)
    except ValueError:
        raise ValueError(f"{MEDIA_THREADS_ENV} must be a whole number") from None
    if not 1 <= threads <= MAXIMUM_MEDIA_THREADS:
        raise ValueError(f"{MEDIA_THREADS_ENV} must be between 1 and {MAXIMUM_MEDIA_THREADS}")
    return threads


# Numeric libraries (numpy's BLAS, OpenMP code) read these at start-up and otherwise use every core.
LIBRARY_THREAD_VARIABLES = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)


def thread_limits(environment: dict[str, str]) -> dict[str, str]:
    """The environment with numeric libraries held to the media thread budget, unless the owner set them."""
    threads = str(media_threads())
    return {**{name: threads for name in LIBRARY_THREAD_VARIABLES}, **environment}


def background_priority() -> dict[str, Any]:
    """Popen options that start a process below normal priority. Its children inherit the lower priority."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.BELOW_NORMAL_PRIORITY_CLASS}
    return {"preexec_fn": lambda: os.nice(BACKGROUND_NICENESS)}

import json
import logging
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.bootstrap import (
    BOOTSTRAP_POLL_SECONDS,
    BOOTSTRAP_TIMEOUT_SECONDS,
    PID_FILENAME,
    READY_FILENAME,
)
from clip_factory.app.worker.process_tree import ProcessTree, ensure_worker_containment
from clip_factory.features.jobs import JobQueue
from clip_factory.infrastructure.logging import log_event, scrub_text


logger = logging.getLogger(__name__)
_LOG_TAIL = 600


def stage_python(environment: dict[str, str]) -> str:
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        # The venv redirector creates its own child/job before containment can attach.
        # CPython's launcher marker retains venv resolution when launching the base binary.
        environment["__PYVENV_LAUNCHER__"] = sys.executable
        return str(getattr(sys, "_base_executable", sys.executable))
    return sys.executable


class StageProcess:
    def __init__(self, claim: dict[str, Any], settings: ServiceSettings) -> None:
        self.workspace = settings.work_root / "attempts" / f"{claim['id']}-{claim['lease_token']}"
        self.workspace.mkdir(parents=True, exist_ok=True)
        path = self.workspace / "claim.json"
        path.write_text(json.dumps(claim, default=str), encoding="utf-8")
        environment = dict(os.environ)
        environment.pop("CLIPFARM_API_TOKEN", None)
        environment.update(
            CLIPFARM_DATABASE_URL=settings.database_url,
            CLIPFARM_ARTIFACT_ROOT=str(settings.artifact_root.resolve()),
            CLIPFARM_WORK_ROOT=str(settings.work_root.resolve()),
            CLIPFARM_EDITORIAL_ENABLED=str(settings.editorial_enabled).lower(),
            CLIPFARM_DEFAULT_CLIP_LAYOUT=settings.default_clip_layout,
        )
        ensure_worker_containment()
        self.log = (self.workspace / "process.log").open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            [
                stage_python(environment),
                "-m",
                "clip_factory.app.worker.bootstrap",
                str(path.resolve()),
            ],
            env=environment,
            stdout=self.log,
            stderr=self.log,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            start_new_session=os.name != "nt",
        )
        tree: ProcessTree | None = None
        try:
            tree = ProcessTree(self.process.pid)
            pid_path = self.workspace / PID_FILENAME
            deadline = time.monotonic() + BOOTSTRAP_TIMEOUT_SECONDS
            while not pid_path.is_file():
                if self.process.poll() is not None or time.monotonic() >= deadline:
                    raise OSError("Stage bootstrap did not become ready")
                time.sleep(BOOTSTRAP_POLL_SECONDS)
            interpreter_pid = int(pid_path.read_text(encoding="utf-8"))
            if interpreter_pid != self.process.pid:
                raise OSError("Stage launch did not preserve the contained interpreter identity")
            (self.workspace / READY_FILENAME).touch()
            self.tree = tree
        except (OSError, ValueError):
            if tree is not None:
                tree.close()
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=15)
            self.log.close()
            raise

    def poll(self) -> int | None:
        return self.process.poll()

    def stop(self) -> None:
        self.tree.close()
        if self.process.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(self.process.pid), "/T", "/F"],
                check=False,
                capture_output=True,
                timeout=15,
            )
        else:
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait(timeout=15)

    def outcome(self) -> dict[str, Any]:
        self.log.close()
        return dict(json.loads((self.workspace / "outcome.json").read_text(encoding="utf-8")))

    def close(self) -> None:
        self.stop()
        self.log.close()


def _recent_log(process: StageProcess) -> str:
    path = process.workspace / "process.log"
    try:
        process.log.flush()
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return scrub_text(text, _LOG_TAIL)


def worker_once(
    queue: JobQueue,
    settings: ServiceSettings,
    worker_id: str,
    factory: Callable[[dict[str, Any], ServiceSettings], StageProcess] = StageProcess,
) -> bool:
    claim = queue.claim(worker_id)
    if claim is None:
        return False
    job_id, token = claim["id"], claim["lease_token"]
    if claim["stage"] in {"select", "assess"} and not settings.editorial_enabled:
        log_event(logger, logging.INFO, "job.editorial_disabled", job=job_id, stage=claim["stage"])
        queue.fail(job_id, token, "blocked", {"reason": "editorial_disabled"})
        return True
    process = factory(claim, settings)
    started = time.monotonic()
    next_heartbeat = started
    try:
        while process.poll() is None:
            if time.monotonic() >= next_heartbeat:
                if not queue.heartbeat(job_id, token):
                    log_event(
                        logger, logging.WARNING, "job.lease.lost", job=job_id, stage=claim["stage"]
                    )
                    return True
                next_heartbeat = time.monotonic() + settings.heartbeat_seconds
            if time.monotonic() - started > settings.stage_timeout_seconds:
                log_event(
                    logger, logging.WARNING, "job.stage.timeout", job=job_id, stage=claim["stage"]
                )
                process.stop()
                queue.fail(
                    job_id,
                    token,
                    "blocked",
                    {
                        "reason": "stage_timeout",
                        "ambiguous": claim["stage"] in {"select", "assess"},
                    },
                )
                return True
            time.sleep(min(settings.heartbeat_seconds, 0.25))
        if process.poll() != 0:
            note = _recent_log(process)
            log_event(
                logger,
                logging.ERROR,
                "job.stage.crashed",
                job=job_id,
                stage=claim["stage"],
                exit=process.poll(),
                note=note or None,
            )
            queue.fail(
                job_id,
                token,
                "blocked",
                {
                    "reason": "stage_process_failed",
                    "ambiguous": claim["stage"] in {"select", "assess"},
                },
            )
        else:
            outcome = process.outcome()
            if "failure" in outcome:
                failure = outcome["failure"]
                detail = failure["error"]
                log_event(
                    logger,
                    logging.WARNING,
                    "job.stage.failed",
                    job=job_id,
                    stage=claim["stage"],
                    state=failure["state"],
                    reason=detail.get("message") or detail.get("reason"),
                )
                queue.fail(job_id, token, failure["state"], failure["error"])
            else:
                queue.complete(
                    job_id, token, outcome["result"], outcome["artifacts"], outcome["next_stage"]
                )
    finally:
        process.close()
    return True

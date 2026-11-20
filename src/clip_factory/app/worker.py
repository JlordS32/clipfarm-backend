import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

from clip_factory.features.jobs import JobQueue

from .process_tree import ProcessTree
from .settings import ServiceSettings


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
        )
        self.log = (self.workspace / "process.log").open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "clip_factory.app.stage_entry", str(path.resolve())],
            env=environment,
            stdout=self.log,
            stderr=self.log,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            start_new_session=os.name != "nt",
        )
        try:
            self.tree = ProcessTree(self.process)
        except OSError:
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
        queue.fail(job_id, token, "blocked", {"reason": "editorial_disabled"})
        return True
    process = factory(claim, settings)
    started = time.monotonic()
    next_heartbeat = started
    try:
        while process.poll() is None:
            if time.monotonic() >= next_heartbeat:
                if not queue.heartbeat(job_id, token):
                    return True
                next_heartbeat = time.monotonic() + settings.heartbeat_seconds
            if time.monotonic() - started > settings.stage_timeout_seconds:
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
                queue.fail(job_id, token, failure["state"], failure["error"])
            else:
                queue.complete(
                    job_id, token, outcome["result"], outcome["artifacts"], outcome["next_stage"]
                )
    finally:
        process.close()
    return True

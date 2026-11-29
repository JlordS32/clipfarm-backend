import argparse
import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import uvicorn
from fastapi.encoders import jsonable_encoder

from clip_factory.app.api import create_app
from clip_factory.app.commands import offline
from clip_factory.app.commands import secrets as secrets_command
from clip_factory.app.components import provider_for_runtime, registered_editorial_providers
from clip_factory.app.live.supervised import run_live, run_supervised_recorder
from clip_factory.app.local_env import load_local_environment
from clip_factory.app.operational import effective_settings
from clip_factory.app.publishing import build_publication_runner
from clip_factory.app.scanning import scan_once
from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.process_tree import ProcessTree, ensure_worker_containment
from clip_factory.app.worker.supervisor import stage_python, worker_once
from clip_factory.features.editorial import EDITORIAL_ACCOUNTS
from clip_factory.features.events import ChangeFeed, stop_event_streams
from clip_factory.features.imports import SourceCredit, SourceRegistrar
from clip_factory.features.jobs import JobQueue
from clip_factory.features.processes import (
    ChildSpec,
    Heartbeat,
    HeartbeatStore,
    InstanceLock,
    InstanceRunning,
    Supervisor,
    ensure_port_free,
)
from clip_factory.features.storage import (
    FilesystemArtifactStore,
    RetentionPolicy,
    cleanup_artifacts,
)
from clip_factory.infrastructure.cpu import thread_limits
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import configure_logging, log_event

# The dashboard keeps an event stream open, so shutdown would otherwise wait for the browser to disconnect.
GRACEFUL_SHUTDOWN_SECONDS = 5
logger = logging.getLogger(__name__)


def report_background(message: str) -> None:
    if "exited with code" in message:
        event, level = "process.child.exited", logging.WARNING
    elif "could not be tied" in message:
        event, level = "process.contain.failed", logging.WARNING
    elif "stopped by Ctrl+C" in message:
        event, level = "process.child.stopped", logging.INFO
    else:
        event, level = "process.child.started", logging.INFO
    log_event(logger, level, event, detail=message)


class StreamClosingServer(uvicorn.Server):
    """Ends open dashboard event streams as soon as shutdown starts, so they finish inside the graceful timeout
    instead of being cancelled with a traceback."""

    def handle_exit(self, sig: int, frame: Any) -> None:
        stop_event_streams()
        super().handle_exit(sig, frame)


# A child stopped by Ctrl+C exits with this code, which the supervisor treats as shutdown rather than a crash.
INTERRUPTED_EXIT_CODE = 130


def background_processes(workers: int) -> list[ChildSpec]:
    environment = thread_limits(dict(os.environ))
    # Launch the base interpreter directly so stopping a child cannot orphan a venv redirector.
    python = stage_python(environment)
    module = "clip_factory.app.commands.service"
    specs = [
        ChildSpec("scanner", [python, "-m", module, "scanner"], environment),
        ChildSpec("publisher", [python, "-m", module, "publisher"], environment),
        # Always running; they idle until live watching is switched on in Settings.
        ChildSpec("live", [python, "-m", module, "live"], environment),
        ChildSpec("recorder", [python, "-m", module, "recorder"], environment),
    ]
    specs += [
        ChildSpec(f"worker-{number}", [python, "-m", module, "worker"], environment)
        for number in range(1, workers + 1)
    ]
    return specs


def run_loop(
    args: argparse.Namespace, database: Database, settings: ServiceSettings, worker_id: str
) -> None:
    # One runner for the process's life, so access tokens are reused between uploads.
    publications = (
        build_publication_runner(database, settings) if args.action == "publisher" else None
    )
    while True:
        # Settings saved in the UI take effect on the next claim, without a restart.
        current = effective_settings(database, settings)
        if publications is not None:
            processed = publications.run_once(worker_id)
        elif args.action == "worker":
            processed = worker_once(JobQueue(database, current.queue_policy()), current, worker_id)
        else:
            processed = scan_once(database, current, worker_id)
        if args.once:
            break
        if not processed:
            time.sleep(settings.idle_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="ClipFarm local service and offline tools")
    commands = parser.add_subparsers(dest="action", required=True)
    start = commands.add_parser(
        "start", help="Start the API with a supervised scanner and worker (the whole factory)"
    )
    start.add_argument("--api-only", action="store_true", help="Start only the HTTP API")
    start.add_argument("--workers", type=int, default=1, choices=range(1, 9), metavar="1-8")
    offline_parser = commands.add_parser("offline", help="Process a local file without PostgreSQL")
    offline.configure_parser(offline_parser)
    secrets_command.configure_parser(
        commands.add_parser("secrets", help="Manage the key that encrypts stored credentials")
    )
    for name in ["migrate", "status"]:
        commands.add_parser(name)
    commands.add_parser("resume-account").add_argument("--provider")
    editorial_auth = commands.add_parser("editorial-auth", help="Manage an editorial CLI login")
    editorial_auth.add_argument("provider", choices=EDITORIAL_ACCOUNTS)
    editorial_auth.add_argument("operation", choices=("login", "status", "logout"))
    editorial_auth.add_argument("--profile", choices=("shared", "dedicated"))
    for name in ["worker", "scanner", "publisher", "live"]:
        commands.add_parser(name).add_argument("--once", action="store_true")
    commands.add_parser("recorder", help="Record live sessions while live watching is on")
    submit = commands.add_parser("submit")
    submit.add_argument("source", type=Path)
    for option in ["creator", "source-url", "model", "key"]:
        submit.add_argument("--" + option, required=True)
    for name in ["cancel", "retry"]:
        commands.add_parser(name).add_argument("run_id")
    reconcile = commands.add_parser("reconcile-invocation")
    reconcile.add_argument("invocation_id", type=int)
    reconcile.add_argument("outcome", choices=["completed", "failed", "not_started"])
    cleanup = commands.add_parser("cleanup")
    cleanup.add_argument("--apply", action="store_true")
    cleanup.add_argument("--include-orphans", action="store_true")
    args = parser.parse_args()
    load_local_environment(Path.cwd())
    configure_logging()
    if args.action == "offline":
        offline.run(args, offline_parser)
        return
    if args.action == "editorial-auth":
        account = EDITORIAL_ACCOUNTS[args.provider]
        if args.operation == "status":
            print(json.dumps(jsonable_encoder(account.status(args.profile))))
            return
        try:
            exit_code = account.run_auth(args.operation, args.profile)
        except (OSError, RuntimeError, ValueError) as error:
            raise SystemExit(str(error)) from None
        if exit_code:
            raise SystemExit(exit_code)
        return
    settings = ServiceSettings.from_env()
    secrets_command.warn_ignored_environment()
    if args.action == "start":
        # One factory per data folder and port: a second start would double scanners and workers on one queue.
        lock = InstanceLock(settings.work_root / "clipfarm-start.lock")
        try:
            lock.acquire()
            ensure_port_free(settings.host, settings.port)
        except InstanceRunning as error:
            lock.release()
            raise SystemExit(str(error)) from None
        tree: ProcessTree | None = None

        def contain(pid: int) -> None:
            nonlocal tree
            if tree is None:
                tree = ProcessTree(pid)
            else:
                tree.add_process(pid)

        supervisor = (
            None
            if args.api_only
            else Supervisor(
                background_processes(args.workers), contain=contain, report=report_background
            )
        )
        if supervisor:
            supervisor.start()
        try:
            config = uvicorn.Config(
                create_app(settings),
                host=settings.host,
                port=settings.port,
                timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
            )
            StreamClosingServer(config).run()
        finally:
            if supervisor:
                supervisor.stop()
            if tree is not None:
                tree.close()
            lock.release()
        return
    database = Database(settings.database_url)
    try:
        database.migrate()
        queue = JobQueue(database, settings.queue_policy(), runtime_provider=provider_for_runtime)
        if args.action == "migrate":
            print("Database migrations applied")
        elif args.action == "secrets":
            secrets_command.run(args, database)
        elif args.action == "submit":
            store = FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes)
            result = SourceRegistrar(
                queue,
                store,
                settings.work_root,
                settings.upload_limit_bytes,
                settings.storage_limit_bytes,
                detector_id=settings.detector_id,
                ranker_id=settings.ranker_id,
                editorial_runtime=settings.editorial_runtime,
            ).submit_file(
                args.source, SourceCredit(args.creator, args.source_url), args.model, args.key
            )
            print(json.dumps(result, default=str))
        elif args.action == "cleanup":
            result = cleanup_artifacts(
                database,
                FilesystemArtifactStore(settings.artifact_root, settings.storage_limit_bytes),
                apply=args.apply,
                policy=RetentionPolicy(include_orphans=args.include_orphans),
            )
            result["pruned_changes"] = ChangeFeed(database).prune(apply=args.apply)
            print(json.dumps(result))
        elif args.action in {"worker", "scanner", "publisher", "live", "recorder"}:
            worker_id = str(uuid4())
            try:
                with Heartbeat(HeartbeatStore(database), worker_id, args.action):
                    if args.action == "live":
                        ensure_worker_containment()
                        run_live(database, settings, worker_id, once=args.once)
                    elif args.action == "recorder":
                        run_supervised_recorder(database, settings)
                    else:
                        run_loop(args, database, settings, worker_id)
            except KeyboardInterrupt:
                # Leases left behind expire and are reclaimed, so stopping mid-job loses no work.
                raise SystemExit(INTERRUPTED_EXIT_CODE) from None
        elif args.action == "resume-account":
            queue.register_accounts(registered_editorial_providers())
            provider = args.provider or provider_for_runtime(
                effective_settings(database, settings).editorial_runtime
            )
            print(json.dumps(queue.resume_account(provider), default=str))
        else:
            actions: dict[str, Callable[[], Any]] = {
                "status": lambda: queue.list_runs(),
                "cancel": lambda: queue.cancel(args.run_id),
                "retry": lambda: queue.retry(args.run_id),
                "reconcile-invocation": lambda: queue.reconcile_invocation(
                    args.invocation_id, args.outcome
                ),
            }
            print(json.dumps(actions[args.action](), default=str))
    finally:
        database.close()


if __name__ == "__main__":
    main()

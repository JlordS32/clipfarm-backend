import argparse
import json
import time
from pathlib import Path
from uuid import uuid4

from clip_factory.app.live.service import live_status, process_live_once, run_recorders
from clip_factory.app.live.settings import LiveSettings
from clip_factory.app.live.supervised import observe_with_rules
from clip_factory.app.local_env import load_local_environment
from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.process_tree import ensure_worker_containment
from clip_factory.features.api import public_data
from clip_factory.features.streamers import Streamers, WatchConfig
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import configure_logging

MAXIMUM_WATCH_CONFIG_BYTES = 32768


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ClipFarm live observation, capture and moment intake"
    )
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("watch").add_argument("config", type=Path)
    for name in ["enable", "disable"]:
        command = commands.add_parser(name)
        command.add_argument("watch_id")
        command.add_argument("--candidates-only", action="store_true")
    commands.add_parser("status")
    for name in ["observer", "coordinator", "moments"]:
        commands.add_parser(name).add_argument("--once", action="store_true")
    recorder = commands.add_parser("recorder")
    recorder.add_argument(
        "--duration", type=float, help="Optional bounded development run in seconds"
    )
    args = parser.parse_args()
    if args.action == "recorder" and args.duration is not None and not 0 < args.duration <= 3600:
        parser.error("--duration must be greater than zero and at most 3600 seconds")
    load_local_environment(Path.cwd())
    configure_logging()
    service = ServiceSettings.from_env()
    settings = LiveSettings.from_env(service)
    database = Database(service.database_url)
    try:
        database.migrate()
        streamers = Streamers(database, settings.observer_policy)
        if args.action == "watch":
            if args.config.stat().st_size > MAXIMUM_WATCH_CONFIG_BYTES:
                raise ValueError("Watch configuration is too large")
            print(
                json.dumps(
                    public_data(
                        streamers.upsert_watch(
                            WatchConfig.model_validate_json(args.config.read_text(encoding="utf-8"))
                        )
                    ),
                    default=str,
                )
            )
        elif args.action in {"enable", "disable"}:
            changed = streamers.set_enabled(
                args.watch_id, args.action == "enable", candidates_only=args.candidates_only
            )
            print(json.dumps({"changed": changed}))
        elif args.action == "status":
            print(json.dumps(public_data(live_status(database, settings)), default=str))
        elif args.action == "recorder":
            run_recorders(database, settings, duration_seconds=args.duration)
        else:
            ensure_worker_containment()
            owner = str(uuid4())
            while True:
                if args.action == "observer":
                    result: object = {"observed_channels": observe_with_rules(streamers, owner)}
                elif args.action == "coordinator":
                    result = {"sessions": len(streamers.reconcile())}
                else:
                    result = process_live_once(database, service, settings)
                if args.once:
                    print(json.dumps(result, default=str))
                    break
                time.sleep(settings.tick_seconds)
    except KeyboardInterrupt:
        pass
    finally:
        database.close()


if __name__ == "__main__":
    main()

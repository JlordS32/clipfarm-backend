import argparse
import json
import os
import subprocess
from pathlib import Path

from clip_factory.app.components import (
    ComponentConfig,
    create_agent,
    resolve_components,
    validate_component_config,
)
from clip_factory.features.imports import SourceCredit, import_source
from clip_factory.features.storage import FilesystemArtifactStore


def configure_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("source", type=Path)
    parser.add_argument("--creator", required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--broadcast-offset-ms", type=int)
    default_store = Path.home() / ".clipfarm" / "artifacts"
    parser.add_argument(
        "--store", type=Path, default=os.getenv("CLIPFARM_STORE", str(default_store))
    )
    parser.add_argument("--make-clip", action="store_true")
    parser.add_argument(
        "--model", help="Explicit account-available Codex model, required for --make-clip"
    )
    parser.add_argument("--work", type=Path, default=Path.home() / ".clipfarm" / "runs")
    defaults = ComponentConfig()
    parser.add_argument(
        "--detector", default=os.getenv("CLIPFARM_DETECTOR_ID", defaults.detector_id)
    )
    parser.add_argument("--ranker", default=os.getenv("CLIPFARM_RANKER_ID", defaults.ranker_id))


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    if args.make_clip and not args.model:
        parser.error("--make-clip requires explicit --model")
    try:
        component_config = ComponentConfig(args.detector, args.ranker)
        validate_component_config(component_config)
    except ValueError as error:
        parser.error(str(error))

    try:
        credit = SourceCredit(args.creator, args.source_url, args.broadcast_offset_ms)
        store = FilesystemArtifactStore(args.store)
        source_id = import_source(args.source.resolve(), credit, store)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(status=1, message=f"Import failed: {error}\n")
    if args.make_clip:
        from clip_factory.app.pipeline.offline import run_pipeline
        from clip_factory.features.jobs import QueuePolicy

        max_calls = QueuePolicy().max_invocations_per_source
        components = resolve_components(component_config)
        report = run_pipeline(
            source_id,
            store,
            components.transcriber,
            components.detector,
            components.ranker,
            create_agent(component_config, args.model, max_calls=max_calls),
            components.renderer,
            args.work,
            framing_estimator=components.framing_estimator,
            component_ids=components.config.snapshot(),
        )
        print(report)
        return
    print(json.dumps({"source_id": source_id, "manifest": str(store.path_for(source_id))}))


def main() -> None:
    parser = argparse.ArgumentParser(description="ClipFarm offline source import")
    configure_parser(parser)
    run(parser.parse_args(), parser)


if __name__ == "__main__":
    main()

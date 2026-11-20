import argparse
import json
import os
import subprocess
from pathlib import Path

from clip_factory.features.imports import SourceCredit, import_source
from clip_factory.features.storage import FilesystemArtifactStore


def main() -> None:
    parser = argparse.ArgumentParser(description="ClipFarm offline source import")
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
    args = parser.parse_args()
    if args.make_clip and not args.model:
        parser.error("--make-clip requires explicit --model")

    try:
        credit = SourceCredit(args.creator, args.source_url, args.broadcast_offset_ms)
        store = FilesystemArtifactStore(args.store)
        source_id = import_source(args.source.resolve(), credit, store)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(status=1, message=f"Import failed: {error}\n")
    if args.make_clip:
        from clip_factory.app.pipeline import run_pipeline
        from clip_factory.features.detection import HeuristicDetector, ScoreRanker
        from clip_factory.features.editorial import CodexAgent
        from clip_factory.features.processing import FFmpegRenderer, WhisperTranscriber

        report = run_pipeline(
            source_id,
            store,
            WhisperTranscriber(),
            HeuristicDetector(),
            ScoreRanker(),
            CodexAgent(args.model),
            FFmpegRenderer(),
            args.work,
        )
        print(report)
        return
    print(json.dumps({"source_id": source_id, "manifest": str(store.path_for(source_id))}))


if __name__ == "__main__":
    main()

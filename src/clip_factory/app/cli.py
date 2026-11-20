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
    args = parser.parse_args()
    try:
        credit = SourceCredit(args.creator, args.source_url, args.broadcast_offset_ms)
        store = FilesystemArtifactStore(args.store)
        source_id = import_source(args.source.resolve(), credit, store)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(status=1, message=f"Import failed: {error}\n")
    print(json.dumps({"source_id": source_id, "manifest": str(store.path_for(source_id))}))


if __name__ == "__main__":
    main()

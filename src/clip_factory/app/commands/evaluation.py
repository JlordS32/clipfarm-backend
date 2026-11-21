import argparse
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from clip_factory.app.components import (
    ComponentConfig,
    create_agent,
    resolve_components,
    validate_component_config,
)
from clip_factory.app.pipeline.offline import run_pipeline
from clip_factory.features.evaluation import EvaluationCase, evaluate_manifest, load_manifest
from clip_factory.features.imports import SourceCredit, import_source
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.limits import SOURCE_WINDOW_MAX_MS

SOURCE_DURATION_TOLERANCE_MS = 150
ARTIFACT_STORAGE_LIMIT_BYTES = 5 * 1024 * 1024 * 1024
MAXIMUM_CASE_INVOCATIONS = 3


class PipelineCaseRunner:
    def __init__(self, model: str, config: ComponentConfig, store_root: Path) -> None:
        self.model = model
        self.config = config
        self.store_root = store_root

    def __call__(self, case: EvaluationCase, *, max_invocations: int, work_root: Path) -> Path:
        if not 0 < max_invocations <= MAXIMUM_CASE_INVOCATIONS:
            raise ValueError(
                "Evaluation runner requires an invocation ceiling between one and three"
            )
        work_root.mkdir(parents=True, exist_ok=True)
        actual_duration: int | None = None
        actual_digest: str | None = None
        try:
            store = FilesystemArtifactStore(self.store_root, max_bytes=ARTIFACT_STORAGE_LIMIT_BYTES)
            source_id = import_source(
                case.source_path.resolve(),
                SourceCredit(**case.credit.model_dump()),
                store,
            )
            source_manifest: dict[str, Any] = json.loads(
                store.path_for(source_id).read_text(encoding="utf-8")
            )
            actual_digest = source_manifest["media_artifact_id"]
            if case.source_digest is None or actual_digest != case.source_digest:
                raise ValueError("Imported source digest differs from the evaluated source")
            actual_duration = source_manifest["media"]["duration_ms"]
            if (
                not isinstance(actual_duration, int)
                or isinstance(actual_duration, bool)
                or not 0 < actual_duration <= SOURCE_WINDOW_MAX_MS
                or abs(actual_duration - case.duration_ms) > SOURCE_DURATION_TOLERANCE_MS
            ):
                raise ValueError(
                    "Actual source duration does not match the bounded evaluation case"
                )
            components = resolve_components(self.config)
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            report: dict[str, object] = {
                "source_digest": case.source_digest,
                "actual_source_digest": actual_digest,
                "source_credit": case.credit.model_dump(),
                "status": "needs_review",
                "owner_approved": False,
                "editorial_calls": 0,
                "editorial_executions": [],
                "model": self.model,
                "component_ids": self.config.snapshot(),
                "error": f"Source preflight failed: {type(error).__name__}: {error}",
                "technical": {
                    "status": "preflight_failed",
                    "expected_source_duration_ms": case.duration_ms,
                    "actual_source_duration_ms": actual_duration,
                },
            }
            path = work_root / "preflight-report.json"
            path.write_text(json.dumps(report, indent=2), encoding="utf-8")
            return path
        return run_pipeline(
            source_id,
            store,
            components.transcriber,
            components.detector,
            components.ranker,
            create_agent(self.config, self.model, max_calls=max_invocations),
            components.renderer,
            work_root,
            framing_estimator=components.framing_estimator,
            component_ids=components.config.snapshot(),
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze bounded saved-source evaluation cases")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--store", type=Path, default=Path.home() / ".clipfarm" / "artifacts")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--analyze", action="store_true", help="Analyze existing reports (default)")
    mode.add_argument(
        "--execute", action="store_true", help="Allow bounded new pipeline executions"
    )
    parser.add_argument("--model", help="Explicit account-available Codex model for execution")
    parser.add_argument(
        "--rerun", action="store_true", help="Request new work within remaining budgets"
    )
    defaults = ComponentConfig()
    parser.add_argument(
        "--detector", default=os.getenv("CLIPFARM_DETECTOR_ID", defaults.detector_id)
    )
    parser.add_argument("--ranker", default=os.getenv("CLIPFARM_RANKER_ID", defaults.ranker_id))
    args = parser.parse_args()
    if args.execute and (not args.model or not args.model.strip()):
        parser.error("--execute requires explicit --model")
    if args.rerun and not args.execute:
        parser.error("--rerun requires --execute")
    try:
        manifest = load_manifest(args.manifest)
        store_root = args.store.expanduser().resolve()
        runner = None
        if args.execute:
            config = ComponentConfig(args.detector, args.ranker)
            validate_component_config(config)
            runner = PipelineCaseRunner(args.model, config, store_root)
        path = evaluate_manifest(
            manifest,
            args.output.expanduser(),
            execute=args.execute,
            runner=runner,
            artifact_root=store_root,
            rerun=args.rerun,
        )
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(status=1, message=f"Evaluation failed: {error}\n")
    print(path)


if __name__ == "__main__":
    main()

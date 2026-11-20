import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

from clip_factory.app.components import ComponentConfig
from clip_factory.app.evaluation_cli import PipelineCaseRunner, main
from clip_factory.features.evaluation import EvaluationCase, EvaluationCredit, EvaluationManifest
from clip_factory.features.imports import SourceCredit
from clip_factory.features.storage import FilesystemArtifactStore


class EvaluationCliTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source.fixture"
        self.source.write_bytes(b"bounded fixture source")
        self.source_digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.case = EvaluationCase(
            case_id="fixture",
            category="ordinary",
            source_path=self.source,
            source_digest=self.source_digest,
            duration_ms=2000,
            credit=EvaluationCredit(creator="fixture", original_url="https://example.com/source"),
        )
        self.manifest = self.root / "manifest.json"
        self.output = self.root / "evaluation"
        self.store = self.root / "store"
        self.write_manifest(self.case)

    def write_manifest(self, case: EvaluationCase) -> None:
        manifest = EvaluationManifest(evaluation_id="cli-fixture", cases=[case])
        self.manifest.write_text(manifest.model_dump_json(), encoding="utf-8")

    def invoke(self, *options: str) -> None:
        arguments = [
            "clipfarm-evaluate",
            str(self.manifest),
            "--output",
            str(self.output),
            "--store",
            str(self.store),
            *options,
        ]
        with patch.object(sys, "argv", arguments), contextlib.redirect_stdout(io.StringIO()):
            main()

    def imported_source(
        self, source: Path, credit: SourceCredit, store: FilesystemArtifactStore
    ) -> str:
        media_id = store.put_file(source)
        manifest = self.root / "imported-source.json"
        manifest.write_text(
            json.dumps(
                {
                    "media_artifact_id": media_id,
                    "credit": asdict(credit),
                    "media": {"duration_ms": 2000},
                }
            ),
            encoding="utf-8",
        )
        return store.put_file(manifest)

    def test_default_and_explicit_analysis_never_construct_execution_adapters(self) -> None:
        existing = self.root / "existing-report.json"
        existing.write_text(
            json.dumps(
                {
                    "source_digest": self.source_digest,
                    "editorial_calls": 0,
                    "status": "reject",
                    "decision": {"disposition": "reject"},
                }
            ),
            encoding="utf-8",
        )
        self.write_manifest(self.case.model_copy(update={"run_report": existing}))
        with (
            patch("clip_factory.app.evaluation_cli.PipelineCaseRunner") as runner,
            patch("clip_factory.app.evaluation_cli.resolve_components") as resolve,
            patch("clip_factory.app.evaluation_cli.CodexAgent") as agent,
            patch("clip_factory.app.evaluation_cli.import_source") as importer,
        ):
            self.invoke()
            self.invoke("--analyze")
        runner.assert_not_called()
        resolve.assert_not_called()
        agent.assert_not_called()
        importer.assert_not_called()
        self.assertFalse(self.store.exists())
        report = json.loads((self.output / "evaluation-report.json").read_text())
        self.assertEqual(report["mode"], "analysis")
        self.assertEqual(report["case_results"][0]["analysis"]["model_selection"], "reject")

    def test_execution_requires_model_and_rerun_requires_execution(self) -> None:
        for options in (("--execute",), ("--rerun",), ("--execute", "--model", " ")):
            with (
                self.subTest(options=options),
                patch("clip_factory.app.evaluation_cli.evaluate_manifest") as evaluate,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as raised,
            ):
                self.invoke(*options)
            self.assertEqual(raised.exception.code, 2)
            evaluate.assert_not_called()

    def test_execution_passes_remaining_call_ceiling_and_reruns_share_ledger(self) -> None:
        limits: list[int] = []

        def pipeline(*args: Any, **kwargs: Any) -> Path:
            work_root = args[7]
            limits.append(agent.call_args.kwargs["max_calls"])
            calls = 2 if len(limits) == 1 else 1
            path = work_root / "pipeline-report.json"
            path.write_text(
                json.dumps(
                    {
                        "source_id": args[0],
                        "source_digest": self.source_digest,
                        "editorial_calls": calls,
                        "editorial_executions": [],
                        "status": "reject",
                        "decision": {"disposition": "reject"},
                        "model": "explicit-model",
                        "component_ids": kwargs["component_ids"],
                        "execution_number": len(limits),
                    }
                ),
                encoding="utf-8",
            )
            return path

        with (
            patch(
                "clip_factory.app.evaluation_cli.import_source", side_effect=self.imported_source
            ),
            patch("clip_factory.app.evaluation_cli.CodexAgent") as agent,
            patch("clip_factory.app.evaluation_cli.WhisperTranscriber"),
            patch("clip_factory.app.evaluation_cli.FFmpegRenderer"),
            patch("clip_factory.app.evaluation_cli.run_pipeline", side_effect=pipeline) as execute,
        ):
            self.invoke("--execute", "--model", "explicit-model")
            self.invoke("--execute", "--model", "explicit-model")
            self.invoke("--execute", "--model", "explicit-model", "--rerun")
            self.invoke("--execute", "--model", "explicit-model", "--rerun")
        self.assertEqual(limits, [3, 1])
        self.assertEqual(execute.call_count, 2)
        report = json.loads((self.output / "evaluation-report.json").read_text())
        self.assertEqual(report["charged_total_invocations"], 3)
        self.assertEqual(report["case_results"][0]["execution_status"], "budget_exhausted")

    def test_known_duration_failure_returns_zero_call_report_before_adapter_construction(
        self,
    ) -> None:
        case = self.case.model_copy(update={"duration_ms": 1000})
        runner = PipelineCaseRunner("explicit-model", ComponentConfig(), self.store)
        with (
            patch(
                "clip_factory.app.evaluation_cli.import_source", side_effect=self.imported_source
            ),
            patch("clip_factory.app.evaluation_cli.CodexAgent") as agent,
            patch("clip_factory.app.evaluation_cli.run_pipeline") as pipeline,
        ):
            path = runner(case, max_invocations=2, work_root=self.root / "duration-failure")
        report = json.loads(path.read_text())
        self.assertEqual(report["editorial_calls"], 0)
        self.assertEqual(report["source_digest"], self.source_digest)
        self.assertEqual(report["technical"]["actual_source_duration_ms"], 2000)
        self.assertEqual(report["status"], "needs_review")
        agent.assert_not_called()
        pipeline.assert_not_called()

    def test_import_failure_is_zero_call_but_pipeline_exception_is_not_reclassified(self) -> None:
        runner = PipelineCaseRunner("explicit-model", ComponentConfig(), self.store)
        with patch(
            "clip_factory.app.evaluation_cli.import_source",
            side_effect=ValueError("invalid source"),
        ):
            path = runner(self.case, max_invocations=3, work_root=self.root / "import-failure")
        self.assertEqual(json.loads(path.read_text())["editorial_calls"], 0)
        with (
            patch(
                "clip_factory.app.evaluation_cli.import_source", side_effect=self.imported_source
            ),
            patch("clip_factory.app.evaluation_cli.CodexAgent", return_value=Mock()),
            patch("clip_factory.app.evaluation_cli.WhisperTranscriber"),
            patch("clip_factory.app.evaluation_cli.FFmpegRenderer"),
            patch(
                "clip_factory.app.evaluation_cli.run_pipeline",
                side_effect=OSError("post-launch loss"),
            ),
            self.assertRaises(OSError),
        ):
            runner(self.case, max_invocations=3, work_root=self.root / "pipeline-failure")

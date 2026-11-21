import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock

from pydantic import ValidationError

from clip_factory.features.evaluation import (
    EvaluationCase,
    EvaluationCredit,
    EvaluationManifest,
    ExpectedLabel,
    OwnerReview,
    evaluate_manifest,
    load_manifest,
)


class EvaluationTests(unittest.TestCase):
    def test_ambiguous_or_malformed_execution_metadata_does_not_release_reservations(self) -> None:
        for index, executions in enumerate(
            [
                [{"failure": {"state": "blocked", "ambiguous": True}}],
                [{"nested": {"failure": {"ambiguous": True}}}],
                [{"failure": {"ambiguous": "unknown"}}],
                [{"failure": "unknown"}],
                [{"failure": {"state": "blocked"}}],
                ["not-an-execution"],
                {"not": "an-execution-list"},
            ]
        ):
            with self.subTest(executions=executions):
                case = self.case(f"metadata-{index}")
                output = self.root / f"metadata-output-{index}"

                def runner(
                    case: EvaluationCase,
                    *,
                    max_invocations: int,
                    work_root: Path,
                    executions: object = executions,
                ) -> Path:
                    return self.write_report(
                        case, calls=1, directory=work_root, editorial_executions=executions
                    )

                path = evaluate_manifest(self.manifest(case), output, execute=True, runner=runner)
                report = json.loads(path.read_text())
                self.assertEqual(report["charged_total_invocations"], 3)
                self.assertEqual(report["unknown_reservations"][0]["state"], "unknown")
                blocked = Mock()
                evaluate_manifest(
                    self.manifest(case), output, execute=True, rerun=True, runner=blocked
                )
                blocked.assert_not_called()

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "evaluation"
        self.credit = EvaluationCredit(creator="fixture", original_url="https://example.com/source")

    def case(self, case_id: str = "fixture", **overrides: Any) -> EvaluationCase:
        source = self.root / f"{case_id}.source"
        source.write_bytes(case_id.encode())
        fields: dict[str, Any] = {
            "case_id": case_id,
            "category": "quiet_worthwhile",
            "source_path": source,
            "source_digest": hashlib.sha256(source.read_bytes()).hexdigest(),
            "credit": self.credit,
            "duration_ms": 4000,
            "source_offset_ms": 10000,
            "expected": ExpectedLabel(
                disposition="keep",
                reason="independently observed event",
                reviewer="owner",
                independent=True,
                start_ms=1000,
                end_ms=2000,
            ),
        }
        return EvaluationCase.model_validate(fields | overrides)

    def manifest(self, *cases: EvaluationCase, **overrides: Any) -> EvaluationManifest:
        return EvaluationManifest.model_validate(
            {
                "evaluation_id": "bounded-evaluation",
                "cases": list(cases),
                **overrides,
            }
        )

    def write_report(
        self,
        case: EvaluationCase,
        *,
        calls: int = 1,
        directory: Path | None = None,
        proposals: list[dict[str, Any]] | None = None,
        **overrides: Any,
    ) -> Path:
        directory = directory or self.root / case.case_id
        directory.mkdir(parents=True, exist_ok=True)
        report = {
            "source_id": "fixture-source-manifest",
            "source_digest": case.source_digest,
            "status": "ready_for_review",
            "editorial_calls": calls,
            "revision": 0,
            "owner_approved": True,
            "decision": {"disposition": "keep", "start_ms": 1000, "end_ms": 2000},
            "assessment": {"outcome": "accept"},
            "component_ids": {"detector_id": "fixture-v1", "ranker_id": "fixture-order-v1"},
            "model": "configured-test-model",
            "pipeline_version": "fixture-pipeline-v1",
            "technical": {"width": 1080, "height": 1920, "duration_ms": 1000, "has_audio": True},
            "editorial_executions": [
                {"runtime_policy": "fixture-runtime-v1", "elapsed_seconds": 2}
            ],
            **overrides,
        }
        path = directory / "report.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        (directory / "packet.json").write_text(
            json.dumps(
                {
                    "packet_id": report["source_id"],
                    "candidates": proposals or [],
                }
            ),
            encoding="utf-8",
        )
        return path

    def analyze(self, manifest: EvaluationManifest, **kwargs: Any) -> dict[str, Any]:
        return json.loads(evaluate_manifest(manifest, self.output, **kwargs).read_text())

    def test_default_analysis_separates_labels_recall_model_and_owner_outcomes(self) -> None:
        case = self.case(split="held_out")
        path = self.write_report(case, proposals=[])
        case = case.model_copy(update={"run_report": path})
        runner = Mock()
        report = self.analyze(self.manifest(case), runner=runner)
        runner.assert_not_called()
        result = report["case_results"][0]
        analysis = result["analysis"]
        self.assertEqual(result["case"]["split"], "held_out")
        self.assertTrue(result["case"]["expected"]["independent"])
        self.assertEqual(analysis["model_selection"], "keep")
        self.assertEqual(analysis["detector_expected_interval_coverage"], 0)
        self.assertEqual(analysis["selection_expected_interval_coverage"], 1)
        self.assertTrue(analysis["selected_expected_event_without_detector_overlap"])
        self.assertTrue(analysis["quality_metrics_eligible"])
        self.assertTrue(analysis["selection_matches_expected"])
        self.assertFalse(analysis["owner_approved_exact_revision"])
        self.assertEqual(report["charged_total_invocations"], 1)
        self.assertEqual(self.analyze(self.manifest(case))["charged_total_invocations"], 1)

    def test_non_independent_labels_do_not_produce_quality_metrics(self) -> None:
        case = self.case(
            expected=ExpectedLabel(
                disposition="keep",
                reason="exploratory label made after seeing output",
                independent=False,
                start_ms=1000,
                end_ms=2000,
            )
        )
        path = self.write_report(
            case,
            proposals=[
                {
                    "candidate_id": "matching",
                    "source_digest": case.source_digest,
                    "start_ms": 1000,
                    "end_ms": 2000,
                }
            ],
        )
        report = self.analyze(self.manifest(case.model_copy(update={"run_report": path})))
        analysis = report["case_results"][0]["analysis"]
        for field in (
            "selection_matches_expected",
            "detector_expected_interval_coverage",
            "selection_expected_interval_coverage",
            "selected_expected_event_without_detector_overlap",
        ):
            self.assertIsNone(analysis[field], field)
        self.assertFalse(analysis["quality_metrics_eligible"])
        self.assertEqual(analysis["quality_metrics_reason"], "non_independent_expected_label")
        self.assertFalse(report["coverage"]["worthwhile"])
        self.assertFalse(report["coverage"]["quiet_worthwhile"])

    def test_wrong_source_digest_prevents_execution_and_coverage_credit(self) -> None:
        case = self.case(source_digest="a" * 64)
        runner = Mock()
        report = self.analyze(self.manifest(case), execute=True, runner=runner)
        runner.assert_not_called()
        self.assertEqual(report["case_results"][0]["status"], "source_mismatch")
        self.assertIn("worthwhile", report["missing_coverage"])

    def test_manifest_bounds_and_label_interval_are_validated(self) -> None:
        with self.assertRaises(ValidationError):
            self.case(duration_ms=120001)
        with self.assertRaises(ValidationError):
            self.case(duration_ms=1000)
        with self.assertRaises(ValidationError):
            self.manifest(self.case("one"), self.case("two"), max_cases=1)
        for overrides in ({"max_invocations_per_case": 4}, {"max_total_invocations": 16}):
            with self.subTest(overrides=overrides), self.assertRaises(ValidationError):
                self.manifest(**overrides)
        with self.assertRaises(ValueError):
            self.analyze(self.manifest(), rerun=True)
        with self.assertRaises(ValueError):
            self.analyze(self.manifest(), execute=True)

    def test_source_budget_survives_reruns_renames_and_configuration_changes(self) -> None:
        case = self.case()
        limits: list[int] = []

        def runner(case: EvaluationCase, *, max_invocations: int, work_root: Path) -> Path:
            limits.append(max_invocations)
            return self.write_report(
                case,
                calls=2 if len(limits) == 1 else 1,
                directory=work_root,
                model=f"model-{len(limits)}",
            )

        self.analyze(self.manifest(case), execute=True, runner=runner)
        self.analyze(self.manifest(case), execute=True, runner=runner)
        self.assertEqual(limits, [3])
        self.analyze(self.manifest(case), execute=True, rerun=True, runner=runner)
        renamed = case.model_copy(update={"case_id": "renamed"})
        report = self.analyze(self.manifest(renamed), execute=True, rerun=True, runner=runner)
        self.assertEqual(limits, [3, 1])
        self.assertEqual(report["charged_total_invocations"], 3)
        self.assertEqual(report["case_results"][0]["execution_status"], "budget_exhausted")

    def test_unknown_callback_failure_keeps_reservation_across_reruns(self) -> None:
        case = self.case()
        runner = Mock(side_effect=OSError("provider result lost"))
        first = self.analyze(self.manifest(case), execute=True, runner=runner)
        second = self.analyze(self.manifest(case), execute=True, rerun=True, runner=runner)
        self.assertEqual(runner.call_count, 1)
        self.assertEqual(first["charged_total_invocations"], 3)
        self.assertEqual(second["charged_total_invocations"], 3)
        self.assertEqual(len(second["unknown_reservations"]), 1)

    def test_total_invocation_and_case_budgets_are_persistent(self) -> None:
        limits: list[int] = []

        def runner(case: EvaluationCase, *, max_invocations: int, work_root: Path) -> Path:
            limits.append(max_invocations)
            return self.write_report(case, calls=min(2, max_invocations), directory=work_root)

        cases = [self.case(name) for name in ("one", "two", "three")]
        report = self.analyze(
            self.manifest(*cases, max_total_invocations=3), execute=True, runner=runner
        )
        self.assertEqual(limits, [3, 1])
        self.assertEqual(report["charged_total_invocations"], 3)
        other_output = self.root / "case-budget"
        evaluate_manifest(self.manifest(cases[0], max_cases=1), other_output)
        path = evaluate_manifest(
            self.manifest(cases[1], max_cases=1), other_output, execute=True, runner=runner
        )
        self.assertEqual(
            json.loads(path.read_text())["case_results"][0]["status"], "case_budget_exhausted"
        )
        self.assertEqual(limits, [3, 1])

    def test_all_historical_usage_counts_before_admitting_any_rerun(self) -> None:
        cases = []
        for name in ("one", "two"):
            case = self.case(name)
            cases.append(case.model_copy(update={"run_report": self.write_report(case, calls=2)}))

        def runner(case: EvaluationCase, *, max_invocations: int, work_root: Path) -> Path:
            self.fail("Historical usage already exceeds the total budget")

        report = self.analyze(
            self.manifest(*cases, max_total_invocations=3),
            execute=True,
            rerun=True,
            runner=runner,
        )
        self.assertEqual(report["charged_total_invocations"], 4)
        self.assertTrue(report["total_budget_exceeded"])
        self.assertTrue(
            all(case["execution_status"] == "budget_exhausted" for case in report["case_results"])
        )

    def test_owner_reviews_remain_bound_to_exact_digest_and_revision(self) -> None:
        case = self.case()
        artifact = self.root / "clip.mp4"
        artifact.write_bytes(b"first exact clip")
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        review = OwnerReview(
            artifact_digest=digest,
            revision=0,
            reviewer="owner",
            action="approve",
            viewed_entire_clip=True,
            reason="viewed complete output",
        )
        path = self.write_report(case, clip_artifact_id=digest)
        case = case.model_copy(
            update={"run_report": path, "artifact_path": artifact, "owner_reviews": [review]}
        )
        first = self.analyze(self.manifest(case))
        self.assertTrue(first["case_results"][0]["analysis"]["owner_approved_exact_revision"])
        artifact.write_bytes(b"changed exact clip")
        corrupt = self.analyze(self.manifest(case))
        self.assertFalse(corrupt["case_results"][0]["analysis"]["owner_approved_exact_revision"])
        self.assertFalse(
            corrupt["case_results"][0]["analysis"]["technical_result"]["artifact_digest_verified"]
        )
        changed_digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        self.write_report(case, revision=1, clip_artifact_id=changed_digest)
        second = self.analyze(self.manifest(case.model_copy(update={"owner_reviews": []})))
        analysis = second["case_results"][0]["analysis"]
        self.assertFalse(analysis["owner_approved_exact_revision"])
        self.assertEqual(analysis["owner_review_history"], [review.model_dump()])
        self.assertEqual(analysis["matching_owner_reviews"], [])

    def test_partial_failed_reports_charge_unknown_usage_once_and_preserve_known_failure(
        self,
    ) -> None:
        case = self.case()
        path = self.write_report(
            case,
            calls=2,
            status="needs_review",
            error="render failed",
            decision={"disposition": "keep", "start_ms": 1000, "end_ms": 2000},
        )
        report = self.analyze(self.manifest(case.model_copy(update={"run_report": path})))
        analysis = report["case_results"][0]["analysis"]
        self.assertEqual(analysis["run_status"], "needs_review")
        self.assertEqual(analysis["model_selection"], "keep")
        self.assertEqual(analysis["technical_result"]["error"], "render failed")
        path.write_text('{"status":', encoding="utf-8")
        manifest = self.manifest(case.model_copy(update={"run_report": path}))
        first = self.analyze(manifest)
        second = self.analyze(manifest)
        self.assertEqual(first["charged_total_invocations"], 5)
        self.assertEqual(second["charged_total_invocations"], 5)
        self.assertTrue(second["case_results"][0]["source_budget_exceeded"])

    def test_empty_and_unlabeled_cases_report_missing_coverage_without_inventing_labels(
        self,
    ) -> None:
        empty = self.analyze(self.manifest())
        self.assertEqual(
            set(empty["missing_coverage"]), {"worthwhile", "ordinary", "quiet_worthwhile"}
        )
        case = self.case(expected=None, category="ordinary")
        path = self.write_report(
            case,
            proposals=[
                {
                    "candidate_id": "loud",
                    "source_digest": case.source_digest,
                    "start_ms": 0,
                    "end_ms": 3000,
                    "score": 999,
                }
            ],
        )
        report = self.analyze(self.manifest(case.model_copy(update={"run_report": path})))
        self.assertIsNone(report["case_results"][0]["analysis"]["selection_matches_expected"])
        self.assertFalse(report["coverage"]["ordinary"])

    def test_manifest_paths_resolve_from_manifest_and_wrong_run_source_cannot_release_budget(
        self,
    ) -> None:
        case = self.case()
        manifest_path = self.root / "manifest.json"
        payload = self.manifest(case).model_dump(mode="json")
        payload["cases"][0]["source_path"] = case.source_path.name
        manifest_path.write_text(json.dumps(payload), encoding="utf-8")
        loaded = load_manifest(manifest_path)
        self.assertEqual(loaded.cases[0].source_path, case.source_path)
        path = self.write_report(case, calls=0, source_digest="b" * 64)
        runner = Mock(return_value=path)
        report = self.analyze(loaded, execute=True, runner=runner)
        self.assertEqual(report["charged_total_invocations"], 3)
        self.assertFalse(report["case_results"][0]["analysis"]["run_source_verified"])
        analysis = report["case_results"][0]["analysis"]
        self.assertFalse(analysis["quality_metrics_eligible"])
        self.assertEqual(analysis["quality_metrics_reason"], "unverified_run_source")
        self.assertIsNone(analysis["selection_matches_expected"])
        self.assertIsNone(analysis["selection_expected_interval_coverage"])

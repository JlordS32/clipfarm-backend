import hashlib
import json
import platform
import time
from pathlib import Path
from typing import Any

from filelock import FileLock

from .analysis import analyze_report, integer, report_matches_source
from .contracts import CaseRunner, EvaluationCase, EvaluationManifest
from .ledger import EvaluationLedger, UsageRecord, digest_file, read_json, write_json

LEDGER_FILENAME = "evaluation-ledger.json"
REPORT_FILENAME = "evaluation-report.json"
LEDGER_LOCK_SECONDS = 10


def _uncertain_execution_metadata(report: dict[str, Any]) -> bool:
    executions = report.get("editorial_executions", [])
    if not isinstance(executions, list) or any(not isinstance(item, dict) for item in executions):
        return True
    pending: list[object] = list(executions)
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            if "ambiguous" in value and value["ambiguous"] is not False:
                return True
            if "failure" in value:
                failure = value["failure"]
                if not isinstance(failure, dict) or not isinstance(failure.get("ambiguous"), bool):
                    return True
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return False


def load_manifest(path: Path) -> EvaluationManifest:
    path = path.resolve()
    manifest = EvaluationManifest.model_validate(read_json(path))
    cases: list[EvaluationCase] = []
    for case in manifest.cases:
        paths = {
            field: (path.parent / value).resolve()
            for field in ["source_path", "run_report", "packet_path", "artifact_path"]
            if isinstance(value := getattr(case, field), Path)
        }
        cases.append(case.model_copy(update=paths))
    return manifest.model_copy(update={"cases": cases})


def _import_report(
    path: Path,
    source_digest: str,
    ledger: EvaluationLedger,
    artifact_root: Path | None,
    reservation: UsageRecord | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    issues: list[str] = []
    try:
        report_digest = digest_file(path)
    except OSError:
        report_digest = None
    duplicate = next(
        (
            record
            for record in ledger.usage
            if record is not reservation
            and record.source_digest == source_digest
            and (
                report_digest is not None
                and record.report_digest == report_digest
                or report_digest is None
                and record.report_digest is None
                and record.report_path == str(path.resolve())
            )
        ),
        None,
    )
    if duplicate is not None and reservation is None:
        try:
            return read_json(path), issues
        except (ValueError, OSError) as error:
            return None, [f"Existing report could not be analyzed: {type(error).__name__}"]
    record = reservation or UsageRecord(source_digest=source_digest, reserved=3, state="imported")
    if reservation is None:
        ledger.usage.append(record)
    record.report_path = str(path.resolve())
    record.report_digest = report_digest
    try:
        report = read_json(path)
    except (ValueError, OSError) as error:
        record.state = "unknown"
        record.error = type(error).__name__
        return None, ["Report is missing or partial; its reserved invocation usage remains charged"]
    calls = integer(report.get("editorial_calls"))
    if _uncertain_execution_metadata(report):
        record.state = "unknown"
        issues.append("Execution metadata is ambiguous or invalid; reservation remains charged")
    elif not report_matches_source(report, source_digest, artifact_root):
        record.state = "unknown"
        issues.append("Unverified report source cannot release reserved invocation usage")
    elif calls is None or calls < 0:
        record.state = "unknown"
        issues.append("Report has no valid invocation count; its reservation remains charged")
    else:
        record.reported_calls = calls
        record.state = "completed" if reservation else "imported"
        if calls > record.reserved:
            issues.append("Runner/report exceeded its reserved invocation ceiling")
    if duplicate is not None and reservation is not None:
        # Returning an old report cannot prove that a newly requested execution used no calls.
        record.reported_calls = None
        record.state = "unknown"
        issues.append("Execution returned an already recorded report; reservation remains charged")
    return report, issues


def _case_result(
    case: EvaluationCase,
    manifest: EvaluationManifest,
    ledger: EvaluationLedger,
    ledger_path: Path,
    output_root: Path,
    artifact_root: Path | None,
    execute: bool,
    rerun: bool,
    runner: CaseRunner | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "case": case.model_dump(mode="json"),
        "status": "not_evaluated",
        "issues": [],
    }
    try:
        source_digest = digest_file(case.source_path)
    except OSError:
        result["issues"].append("Case source is unavailable; execution was not started")
        return result
    result["source_digest"] = source_digest
    if case.source_digest is not None and case.source_digest != source_digest:
        result["status"] = "source_mismatch"
        result["issues"].append("Case source digest does not match the manifest")
        return result
    identity = hashlib.sha256(
        json.dumps(
            [source_digest, case.source_offset_ms, case.duration_ms, case.credit.model_dump()],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    previous_identity = ledger.case_sources.get(case.case_id)
    if previous_identity is not None and previous_identity != identity:
        result["status"] = "source_mismatch"
        result["issues"].append(
            "An existing case identifier cannot silently change source identity"
        )
        return result
    if source_digest not in ledger.source_digests:
        if len(ledger.source_digests) >= manifest.max_cases:
            result["status"] = "case_budget_exhausted"
            result["issues"].append("Persistent evaluation source-case budget is exhausted")
            return result
        ledger.source_digests.append(source_digest)
    ledger.case_sources[case.case_id] = identity
    history = ledger.owner_reviews.setdefault(source_digest, [])
    for review in case.owner_reviews:
        if review not in history:
            history.append(review)
    report_path = case.run_report
    if report_path is None:
        report_path = next(
            (
                Path(record.report_path)
                for record in reversed(ledger.usage)
                if record.source_digest == source_digest and record.report_path is not None
            ),
            None,
        )
    report: dict[str, Any] | None = None
    if report_path is not None:
        report, issues = _import_report(report_path, source_digest, ledger, artifact_root)
        result["issues"].extend(issues)
    if execute and (rerun or report_path is None):
        remaining = min(
            manifest.max_invocations_per_case - ledger.calls(source_digest),
            manifest.max_total_invocations - ledger.calls(),
        )
        if remaining <= 0:
            result["issues"].append("Persistent source or total invocation budget is exhausted")
            result["execution_status"] = "budget_exhausted"
        else:
            assert runner is not None
            reservation = UsageRecord(source_digest=source_digest, reserved=remaining)
            ledger.usage.append(reservation)
            # Persist before handing control to code that can launch a model process.
            write_json(ledger_path, ledger.model_dump(mode="json"))
            started = time.monotonic()
            work_root = output_root / "runs" / reservation.entry_id
            try:
                work_root.mkdir(parents=True)
                resolved_case = case.model_copy(update={"source_digest": source_digest})
                report_path = runner(resolved_case, max_invocations=remaining, work_root=work_root)
                report, issues = _import_report(
                    report_path, source_digest, ledger, artifact_root, reservation
                )
                result["issues"].extend(issues)
                result["execution_status"] = reservation.state
            # Every unknown callback failure must retain its precommitted usage reservation.
            except Exception as error:  # noqa: BLE001
                reservation.state = "unknown"
                reservation.error = type(error).__name__
                result["issues"].append(
                    "Execution failed without proven usage; reservation remains charged for review"
                )
                result["execution_status"] = "unknown"
            finally:
                reservation.elapsed_seconds = time.monotonic() - started
                write_json(ledger_path, ledger.model_dump(mode="json"))
    if report is not None and report_path is not None:
        try:
            result["analysis"] = analyze_report(
                case, source_digest, report_path, report, artifact_root, history
            )
            result["status"] = "analyzed"
        except (ValueError, OSError) as error:
            result["status"] = "analysis_failed"
            result["issues"].append(f"Run evidence became unavailable: {type(error).__name__}")
    result["charged_source_invocations"] = ledger.calls(source_digest)
    result["source_budget_exceeded"] = (
        ledger.calls(source_digest) > manifest.max_invocations_per_case
    )
    return result


def evaluate_manifest(
    manifest: EvaluationManifest,
    output_root: Path,
    *,
    execute: bool = False,
    runner: CaseRunner | None = None,
    artifact_root: Path | None = None,
    rerun: bool = False,
) -> Path:
    if execute and runner is None:
        raise ValueError("Explicit execution requires an injected bounded case runner")
    if rerun and not execute:
        raise ValueError("Rerunning cases requires explicit execution mode")
    output_root = output_root.resolve()
    protected = {
        output_root / LEDGER_FILENAME,
        output_root / REPORT_FILENAME,
        output_root / ".evaluation.lock",
    }
    for case in manifest.cases:
        inputs = [case.source_path, case.run_report, case.packet_path, case.artifact_path]
        if any(path is not None and path.resolve() in protected for path in inputs):
            raise ValueError("Evaluation output files cannot overwrite case evidence")
    output_root.mkdir(parents=True, exist_ok=True)
    ledger_path = output_root / LEDGER_FILENAME
    with FileLock(str(output_root / ".evaluation.lock"), timeout=LEDGER_LOCK_SECONDS):
        ledger = (
            EvaluationLedger.model_validate(read_json(ledger_path))
            if ledger_path.exists()
            else EvaluationLedger(evaluation_id=manifest.evaluation_id)
        )
        if ledger.evaluation_id != manifest.evaluation_id:
            raise ValueError("Evaluation workspace belongs to another manifest identity")
        if execute:
            # All supplied history must count before any case can launch new work.
            for case in manifest.cases:
                _case_result(
                    case,
                    manifest,
                    ledger,
                    ledger_path,
                    output_root,
                    artifact_root,
                    False,
                    False,
                    None,
                )
                write_json(ledger_path, ledger.model_dump(mode="json"))
        cases = []
        for case in manifest.cases:
            cases.append(
                _case_result(
                    case,
                    manifest,
                    ledger,
                    ledger_path,
                    output_root,
                    artifact_root,
                    execute,
                    rerun,
                    runner,
                )
            )
            write_json(ledger_path, ledger.model_dump(mode="json"))
        usable = {
            result["case"]["case_id"]
            for result in cases
            if "source_digest" in result and result["status"] != "source_mismatch"
        }
        independent = [
            case
            for case in manifest.cases
            if case.case_id in usable and case.expected is not None and case.expected.independent
        ]
        coverage = {
            "worthwhile": any(
                case.expected and case.expected.disposition == "keep" for case in independent
            ),
            "ordinary": any(
                case.category == "ordinary"
                and case.expected
                and case.expected.disposition in {"reject", "needs_review"}
                for case in independent
            ),
            "quiet_worthwhile": any(
                case.category == "quiet_worthwhile"
                and case.expected
                and case.expected.disposition == "keep"
                for case in independent
            ),
        }
        result = {
            "schema_version": 1,
            "evaluation_id": manifest.evaluation_id,
            "evaluation_runner_version": "saved-source-evaluation-v1",
            "python_version": platform.python_version(),
            "mode": "execution" if execute else "analysis",
            "manifest": manifest.model_dump(mode="json"),
            "case_results": cases,
            "coverage": coverage,
            "missing_coverage": [name for name, supplied in coverage.items() if not supplied],
            "unevaluated_case_ids": [
                result["case"]["case_id"] for result in cases if result["status"] != "analyzed"
            ],
            "charged_total_invocations": ledger.calls(),
            "total_budget_exceeded": ledger.calls() > manifest.max_total_invocations,
            "unknown_reservations": [
                record.model_dump(mode="json")
                for record in ledger.usage
                if record.state in {"reserved", "unknown"}
            ],
            "quality_acceptance": "Requires independent case labels and whole-output owner review",
        }
        path = output_root / REPORT_FILENAME
        write_json(path, result)
        return path

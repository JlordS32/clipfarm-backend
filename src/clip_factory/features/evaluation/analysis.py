import math
import re
from pathlib import Path
from typing import Any

from .contracts import SHA256_PATTERN, EvaluationCase, OwnerReview
from .ledger import digest_file, read_json


def mapping(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def integer(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def report_matches_source(
    report: dict[str, Any], source_digest: str, artifact_root: Path | None
) -> bool:
    declared = report.get("source_digest")
    if declared is not None:
        return isinstance(declared, str) and declared == source_digest
    source_id = report.get("source_id")
    if artifact_root is None or not isinstance(source_id, str):
        return False
    if not re.fullmatch(SHA256_PATTERN, source_id):
        return False
    try:
        source_manifest = artifact_root / source_id
        return (
            digest_file(source_manifest) == source_id
            and read_json(source_manifest).get("media_artifact_id") == source_digest
        )
    except (OSError, ValueError):
        return False


def overlap(intervals: list[tuple[int, int]], start: int, end: int) -> float:
    bounded = sorted((max(start, a), min(end, b)) for a, b in intervals if a < end and b > start)
    covered = 0
    cursor = start
    for left, right in bounded:
        covered += max(0, right - max(cursor, left))
        cursor = max(cursor, right)
    return covered / (end - start)


def analyze_report(
    case: EvaluationCase,
    source_digest: str,
    report_path: Path,
    report: dict[str, Any],
    artifact_root: Path | None,
    reviews: list[OwnerReview],
) -> dict[str, Any]:
    issues: list[str] = []
    declared_digest = report.get("source_digest")
    source_verified = report_matches_source(report, source_digest, artifact_root)
    if declared_digest is not None and not source_verified:
        issues.append("Run report source digest does not match the case source")
    if not source_verified:
        issues.append("Run report is not verified against the case source digest")
    reported_credit = report.get("source_credit")
    credit_matches = (
        reported_credit == case.credit.model_dump() if reported_credit is not None else None
    )
    if credit_matches is False:
        issues.append("Reported source credit differs from the evaluation manifest")

    packet_path = case.packet_path or report_path.parent / "packet.json"
    packet: dict[str, Any] = {}
    try:
        packet = read_json(packet_path)
        if packet.get("packet_id") != report.get("source_id"):
            issues.append("Detector packet belongs to a different run source")
            packet = {}
    except (OSError, ValueError):
        issues.append("Detector packet is unavailable; proposal recall is unknown")
    intervals: list[tuple[int, int]] = []
    proposal_ids: list[str] = []
    candidates = packet.get("candidates")
    if isinstance(candidates, list):
        for raw in candidates:
            candidate = mapping(raw)
            start, end = integer(candidate.get("start_ms")), integer(candidate.get("end_ms"))
            if (
                candidate.get("source_digest") != source_digest
                or start is None
                or end is None
                or not 0 <= start < end <= case.duration_ms
            ):
                issues.append("Invalid detector proposal excluded from recall analysis")
                continue
            intervals.append((start, end))
            proposal_ids.append(str(candidate.get("candidate_id", "")))

    decision = mapping(report.get("decision"))
    assessment = mapping(report.get("assessment"))
    selected_start = integer(decision.get("start_ms"))
    selected_end = integer(decision.get("end_ms"))
    selected: list[tuple[int, int]] = []
    if decision.get("disposition") == "keep":
        if (
            selected_start is not None
            and selected_end is not None
            and 0 <= selected_start < selected_end <= case.duration_ms
        ):
            selected = [(selected_start, selected_end)]
        else:
            issues.append("Run selected invalid edit boundaries")
    expected = case.expected
    quality_metrics_eligible = bool(expected and expected.independent and source_verified)
    quality_metrics_reason = (
        "missing_expected_label"
        if expected is None
        else "non_independent_expected_label"
        if not expected.independent
        else "unverified_run_source"
        if not source_verified
        else "independent_label_and_verified_source"
    )
    detector_recall = None
    selection_overlap = None
    if (
        quality_metrics_eligible
        and expected is not None
        and expected.start_ms is not None
        and expected.end_ms is not None
    ):
        if isinstance(candidates, list):
            detector_recall = overlap(intervals, expected.start_ms, expected.end_ms)
        selection_overlap = overlap(selected, expected.start_ms, expected.end_ms)

    artifact_digest = report.get("clip_artifact_id")
    artifact_verified = False
    artifact_path = case.artifact_path
    if isinstance(artifact_digest, str) and re.fullmatch(SHA256_PATTERN, artifact_digest):
        if artifact_path is None and artifact_root is not None:
            artifact_path = artifact_root / artifact_digest
        if artifact_path is not None:
            try:
                artifact_verified = digest_file(artifact_path) == artifact_digest
                if not artifact_verified:
                    issues.append("Rendered artifact digest does not match the report")
            except OSError:
                issues.append("Rendered artifact is unavailable")
    elif artifact_digest is not None:
        issues.append("Run report contains an invalid rendered artifact digest")
    revision = integer(report.get("revision"))
    matching_reviews = [
        review
        for review in reviews
        if review.artifact_digest == artifact_digest and review.revision == revision
    ]
    latest_review = matching_reviews[-1] if matching_reviews else None
    owner_approved = bool(
        source_verified
        and artifact_verified
        and latest_review
        and latest_review.action == "approve"
        and latest_review.viewed_entire_clip
    )
    executions = report.get("editorial_executions", [])
    executions = executions if isinstance(executions, list) else []
    elapsed = [mapping(item).get("elapsed_seconds") for item in executions]
    observed_times = [
        float(value)
        for value in elapsed
        if isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ]
    return {
        "run_report": str(report_path.resolve()),
        "run_report_digest": digest_file(report_path),
        "run_source_verified": source_verified,
        "reported_source_credit": reported_credit,
        "source_credit_matches_manifest": credit_matches,
        "run_status": report.get("status", "unknown"),
        "model_selection": decision.get("disposition"),
        "model_assessment": assessment.get("outcome"),
        "quality_metrics_eligible": quality_metrics_eligible,
        "quality_metrics_reason": quality_metrics_reason,
        "selection_matches_expected": (
            decision.get("disposition") == expected.disposition
            if quality_metrics_eligible and expected is not None
            else None
        ),
        "detector_proposal_ids": proposal_ids,
        "detector_expected_interval_coverage": detector_recall,
        "selection_expected_interval_coverage": selection_overlap,
        "selected_expected_event_without_detector_overlap": (
            detector_recall == 0 and selection_overlap is not None and selection_overlap > 0
            if detector_recall is not None
            else None
        ),
        "technical_result": {
            "reported": report.get("technical"),
            "artifact_digest_verified": artifact_verified,
            "error": report.get("error"),
        },
        "artifact_digest": artifact_digest,
        "revision": revision,
        "owner_review_history": [review.model_dump() for review in reviews],
        "matching_owner_reviews": [review.model_dump() for review in matching_reviews],
        "owner_approved_exact_revision": owner_approved,
        "versions": {
            key: report.get(key)
            for key in [
                "component_ids",
                "model",
                "pipeline_version",
                "frame_sampler_id",
                "detector",
                "ranker",
                "renderer",
                "agent",
            ]
        },
        "editorial_executions": executions,
        "recorded_editorial_seconds": sum(observed_times) if observed_times else None,
        "issues": issues,
    }

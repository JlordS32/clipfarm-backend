import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from psycopg import Connection

from clip_factory.features.capture import (
    CandidateKind,
    CaptureError,
    CaptureLeaseLost,
    CaptureStore,
    WindowUnavailable,
    materialize_window,
)
from clip_factory.features.imports import CaptureSourceContext, SourceCredit, SourceRegistrar
from clip_factory.features.processing import inspect_media
from clip_factory.features.streamers import validate_capture_lease
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
SOURCE_DURATION_TOLERANCE_MS = 250


def prune_materialized_sources(work_root: Path, session_id: str, pending_keys: set[str]) -> None:
    root = (work_root / "live-sources").resolve()
    session_root = root / str(UUID(session_id))
    if not session_root.exists():
        return
    if session_root.is_symlink() or session_root.resolve().parent != root:
        raise ValueError("Materialization cache is outside its managed root")
    for directory in session_root.iterdir():
        if (
            not CandidateKind.SIGNAL.is_generated_key(directory.name)
            or directory.name in pending_keys
        ):
            continue
        if not directory.is_dir() or directory.is_symlink():
            continue
        (directory / "source.mp4").unlink(missing_ok=True)
        for scratch in directory.glob("clipfarm-window-*"):
            if not scratch.is_dir() or scratch.is_symlink():
                continue
            for name in ("source.mp4", "segments.txt"):
                (scratch / name).unlink(missing_ok=True)
            if not any(scratch.iterdir()):
                scratch.rmdir()
        if not any(directory.iterdir()):
            directory.rmdir()
    if not any(session_root.iterdir()):
        session_root.rmdir()


def materialize_session(
    capture: CaptureStore,
    registrar: SourceRegistrar,
    session: dict[str, Any],
    work_root: Path,
) -> int:
    session_id, token = session["id"], session["lease_token"]

    def admission_guard(connection: Connection[dict[str, Any]]) -> None:
        if not validate_capture_lease(connection, session_id, token):
            raise CaptureLeaseLost("Recorder lost ownership before source registration")

    submitted = 0
    latest = capture.segments.latest_end_ms(session_id)
    for candidate in capture.windows.pending(session_id):
        key = candidate["candidate_key"]
        if not CandidateKind.SIGNAL.is_generated_key(key):
            continue
        # Held moments wait for ranking; windows pinned before ranking existed count as kept.
        if candidate["evidence"].get("selection", "selected") != "selected":
            continue
        if latest < candidate["end_ms"]:
            continue
        try:
            capture.windows.renew(session_id, key, token)
            segments = capture.windows.segments_for(session_id, key)
        except WindowUnavailable as error:
            log_event(
                logger,
                logging.INFO,
                "live.candidate.missed",
                session=session_id,
                candidate=key,
                reason=error,
            )
            capture.windows.release(
                session_id, key, token, state="missed", reason="source_gap_or_expired"
            )
            continue
        destination = work_root / "live-sources" / session_id / key / "source.mp4"
        try:
            if not destination.exists():
                materialize_window(
                    segments, candidate["start_ms"], candidate["end_ms"], destination
                )
            media = inspect_media(destination)
            if (
                not media.has_audio
                or abs(media.duration_ms - (candidate["end_ms"] - candidate["start_ms"]))
                > SOURCE_DURATION_TOLERANCE_MS
            ):
                raise CaptureError("Candidate source failed media validation")
            context = CaptureSourceContext(
                session_id=session_id,
                broadcast_id=session["broadcast_id"],
                epoch=segments[0].epoch,
                start_ms=candidate["start_ms"],
                end_ms=candidate["end_ms"],
                anchor_utc=segments[0].anchor_utc
                + timedelta(milliseconds=candidate["start_ms"] - segments[0].start_ms),
                signal_evidence={
                    name: value
                    for name, value in candidate["evidence"].items()
                    if name != "admission_state"
                },
            )
            run = registrar.submit_file(
                destination,
                SourceCredit(session["creator"], session["original_url"]),
                session["model"],
                f"live:{session_id}:{key}",
                capture_context=context,
                admission_guard=admission_guard,
            )
            capture.windows.release(
                session_id, key, token, source_id=str(run["source_id"]), run_id=str(run["id"])
            )
            destination.unlink(missing_ok=True)
            submitted += 1
        except CaptureLeaseLost:
            raise
        except ValueError as error:
            log_event(
                logger,
                logging.INFO,
                "live.candidate.waiting",
                session=session_id,
                candidate=key,
                reason=error,
            )
            # Queue/storage pressure retains the pinned source for a bounded retry.
            evidence = {**candidate["evidence"], "admission_state": "waiting_capacity"}
            capture.windows.extend(session_id, key, candidate["end_ms"], token, evidence)
            # Time spent held for ranking does not count against the queue's admission budget.
            selected_at = candidate["evidence"].get("selected_at")
            waiting_since = (
                datetime.fromisoformat(selected_at) if selected_at else candidate["created_at"]
            )
            if (
                datetime.now(UTC) - waiting_since
            ).total_seconds() > capture.policy.window_max_age_seconds:
                capture.windows.release(
                    session_id, key, token, state="expired", reason="admission_timeout"
                )
                destination.unlink(missing_ok=True)
        except (OSError, CaptureError) as error:
            log_event(
                logger,
                logging.WARNING,
                "live.candidate.unprepared",
                session=session_id,
                candidate=key,
                reason=error,
            )
            capture.windows.release(
                session_id, key, token, state="missed", reason="source_materialization_failed"
            )
            destination.unlink(missing_ok=True)
    return submitted

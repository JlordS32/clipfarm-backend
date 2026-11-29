import logging
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event
from typing import Any

from clip_factory.app.components import provider_for_runtime
from clip_factory.app.live.materializer import materialize_session, prune_materialized_sources
from clip_factory.app.live.moments import detect_session
from clip_factory.app.live.recorder import RecorderRunner
from clip_factory.app.live.selection import select_moments
from clip_factory.app.live.settings import LiveSettings
from clip_factory.app.settings import ServiceSettings
from clip_factory.app.worker.process_tree import ensure_worker_containment
from clip_factory.features.capture import CaptureError, CaptureStore
from clip_factory.features.detection import (
    LiveChatRepository,
    LiveSignalPolicy,
    LiveSignalRepository,
)
from clip_factory.features.imports import SourceRegistrar
from clip_factory.features.jobs import JobQueue
from clip_factory.features.storage import FilesystemArtifactStore
from clip_factory.features.streamers import (
    CaptureSessionLedger,
    Streamers,
    validate_capture_lease,
)
from clip_factory.infrastructure.database import Database
from clip_factory.infrastructure.logging import log_event

logger = logging.getLogger(__name__)
MAXIMUM_RETIREMENTS_PER_TICK = 100


def build_capture(database: Database, settings: LiveSettings) -> CaptureStore:
    return CaptureStore(
        database,
        settings.capture_root,
        settings.capture_policy,
        validate_capture_lease,
        CaptureSessionLedger(),
    )


def build_registrar(database: Database, service: ServiceSettings) -> SourceRegistrar:
    return SourceRegistrar(
        JobQueue(database, service.queue_policy(), runtime_provider=provider_for_runtime),
        FilesystemArtifactStore(service.artifact_root, service.storage_limit_bytes),
        service.work_root,
        service.upload_limit_bytes,
        service.storage_limit_bytes,
        detector_id=service.detector_id,
        ranker_id=service.ranker_id,
        editorial_runtime=service.editorial_runtime,
    )


def process_live_once(
    database: Database, service: ServiceSettings, settings: LiveSettings
) -> dict[str, int]:
    streamers = Streamers(database, settings.observer_policy)
    capture = build_capture(database, settings)
    registrar = build_registrar(database, service)
    repository = LiveSignalRepository(database)
    detected = submitted = 0
    policy = LiveSignalPolicy()
    for session in streamers.local_sessions(settings.node_id):
        try:
            detected += detect_session(
                repository, capture, session, service.work_root / "live-analysis", policy=policy
            )
            # Serialize proposal extension, ranking and extraction while the recorder keeps appending.
            with repository.locked(session["id"]) as state:
                if state is not None:
                    select_moments(
                        capture,
                        session,
                        state,
                        policy,
                        capture.segments.latest_end_ms(session["id"]),
                    )
                    submitted += materialize_session(capture, registrar, session, service.work_root)
                    prune_materialized_sources(
                        service.work_root,
                        session["id"],
                        {row["candidate_key"] for row in capture.windows.pending(session["id"])},
                    )
        except CaptureError as error:
            log_event(
                logger,
                logging.WARNING,
                "live.candidates.blocked",
                session=session["id"],
                reason=error,
            )
            streamers.record_session_status(
                session["id"], session["lease_token"], "candidate_processing_blocked"
            )
    retired = streamers.retired_sessions(settings.node_id, MAXIMUM_RETIREMENTS_PER_TICK)
    for session_id in retired:
        capture.retention.cleanup_retired(session_id)
        prune_materialized_sources(
            service.work_root,
            session_id,
            {row["candidate_key"] for row in capture.windows.pending(session_id)},
        )
    return {
        "processed_segments": detected,
        "submitted_candidates": submitted,
        "retired_sessions": len(retired),
    }


def run_recorders(
    database: Database,
    settings: LiveSettings,
    *,
    duration_seconds: float | None = None,
    enabled: Callable[[], bool] | None = None,
) -> None:
    ensure_worker_containment()
    streamers = Streamers(database, settings.observer_policy)
    capture = build_capture(database, settings)
    runner = RecorderRunner(
        streamers, capture, LiveSignalRepository(database), settings, read_chat=True
    )
    stop = Event()
    started = time.monotonic()
    active: dict[str, Future[None]] = {}
    with ThreadPoolExecutor(max_workers=settings.observer_policy.node_capacity) as workers:
        try:
            while duration_seconds is None or time.monotonic() - started < duration_seconds:
                for session_id, future in list(active.items()):
                    if future.done():
                        # Exceptions remain local, with no raw provider/process response in logs.
                        if future.exception() is not None:
                            print("Recorder stopped; inspect persisted session/lease status")
                        del active[session_id]
                # Switched off, sessions already recording run on until they drain; none new starts.
                if len(active) < settings.observer_policy.node_capacity and (
                    enabled is None or enabled()
                ):
                    session = streamers.claim_session(settings.node_id)
                    if session is not None:
                        active[session["id"]] = workers.submit(runner.run, session, stop)
                stop.wait(settings.tick_seconds)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()


def live_status(database: Database, settings: LiveSettings) -> dict[str, Any]:
    streamers = Streamers(database, settings.observer_policy)
    capture = build_capture(database, settings)
    repository = LiveSignalRepository(database)
    sessions = streamers.list_sessions()
    session_ids = [session["id"] for session in sessions]
    capture_status = capture.retention.status_many(session_ids)
    detector_states = repository.get_many(session_ids)
    chat_states = LiveChatRepository(database).states(session_ids)
    return {
        "capacity": {
            "recorder_slots": settings.observer_policy.recorder_capacity,
            "node_slots": settings.observer_policy.node_capacity,
        },
        "capture_policy": settings.capture_policy.model_dump(mode="json"),
        "observer": streamers.leadership_status(),
        "watches": streamers.list_watches(),
        "sessions": [
            {
                **session,
                "capture": capture_status[session["id"]],
                "detector": (
                    state.model_dump(mode="json")
                    if (state := detector_states.get(session["id"]))
                    else None
                ),
                "chat": _chat_status(chat_states.get(session["id"])),
            }
            for session in sessions
        ],
        "chat_capability": "anonymous_live_chat",
        "chat_reason": "read_per_session",
    }


def _chat_status(state: dict[str, Any] | None) -> dict[str, Any]:
    if state is None:
        return {"availability": "unknown", "reason": "chat_not_started"}
    return {
        name: state[name]
        for name in ("availability", "reason", "source", "observed_through", "late_messages")
    }
